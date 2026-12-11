"""Exercise the configured gateway, including its wire arguments, entirely offline."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from core import model_adapters
from core.llm_router import BudgetExceededError, LLMRouter, ModelCallError
from scripts.check_secrets import _scan_text


CONFIG_PATH = Path(__file__).resolve().parents[1] / "configs/models.yaml"


def test_minimax_assignment_is_flagged_without_echoing_value():
    marker = "x" * 24
    findings = _scan_text(f"MINIMAX_API_KEY={marker}", "fixture")
    assert len(findings) == 1 and marker not in findings[0]
    assert not _scan_text("MINIMAX_API_KEY=your_minimax_api_key_here", "fixture")


@pytest.fixture
def config():
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))


def write_config(tmp_path, data):
    path = tmp_path / "models.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def test_legacy_roles_and_provider_override(tmp_path, config, monkeypatch):
    del config["providers"], config["models"]
    monkeypatch.setenv("QWEN_MODEL", "offline-override")
    router = LLMRouter(config_path=write_config(tmp_path, config), mock_mode=True, log_dir=tmp_path)
    assert router.complete("challenger", []).used_provider == "doubao"
    response = router.complete("ping", [], provider_override="qwen")
    assert (response.used_provider, response.model) == ("qwen", "offline-override")


def test_add_provider_and_switch_role_using_only_yaml(tmp_path, config, monkeypatch):
    config["providers"]["local"] = dict(
        config["providers"]["qwen"], api_key_env="LOCAL_CHAT_KEY", base_url="http://localhost/v1",
        base_url_env="LOCAL_CHAT_URL", timeout_seconds=7, max_retries=2,
    )
    config["models"]["review"] = dict(
        config["models"]["qwen"], model="local-review", provider="local", model_env=None,
        temperature=0.25, provider_options={"top_p": 0.8},
    )
    config["roles"]["primary_reviewer"]["model"] = "review"
    config["pricing_cny_per_1k_tokens"]["local"] = {"input": 0.01, "output": 0.02}
    path = write_config(tmp_path, config)

    offline = LLMRouter(config_path=path, mock_mode=True, log_dir=tmp_path)
    response = offline.complete("primary_reviewer", [])
    assert (response.requested_provider, response.used_provider, response.model) == (
        "local", "local", "local-review"
    )
    assert response.cost_cny == (response.prompt_tokens * 0.01 + response.completion_tokens * 0.02) / 1000

    monkeypatch.setenv("LOCAL_CHAT_KEY", "local-fixture")
    monkeypatch.setenv("LOCAL_CHAT_URL", "http://localhost/override")
    sdk = MagicMock()
    monkeypatch.setattr(model_adapters, "OpenAI", sdk)
    create = sdk.return_value.__enter__.return_value.chat.completions.create
    reply = MagicMock()
    reply.choices[0].message.content = '{"ok": true}'
    reply.usage.prompt_tokens, reply.usage.completion_tokens = 21, 6
    create.side_effect = [RuntimeError("private SDK diagnostic"), RuntimeError(), reply, reply]
    router = LLMRouter(config_path=path, mock_mode=False, log_dir=tmp_path)
    messages = [{"role": "user", "content": "synthetic row marker"}]
    result = router.complete("primary_reviewer", messages)
    assert create.call_count == 3 and router.call_count == 3
    assert not result.used_fallback and result.parsed_json == {"ok": True}
    sdk.assert_called_with(
        api_key="local-fixture", base_url="http://localhost/override", timeout=7, max_retries=0,
    )
    create.assert_called_with(
        model="local-review", messages=messages, temperature=0.25, response_format={"type": "json_object"},
        max_tokens=512, extra_body={"top_p": 0.8},
    )
    router.complete("primary_reviewer", messages, expect_json=False, temperature=0)
    assert "response_format" not in create.call_args.kwargs
    assert create.call_args.kwargs["temperature"] == 0
    log = next(tmp_path.glob("audit*.jsonl")).read_text(encoding="utf-8")
    assert all(marker not in log for marker in ("local-fixture", "synthetic row marker", "private SDK diagnostic"))
    assert [json.loads(line)["status"] for line in log.splitlines()][-4:] == [
        "failed_reserved", "failed_reserved", "ok", "ok",
    ]


def test_missing_api_key_env_field_omits_other_config_values(tmp_path, config):
    del config["providers"]["deepseek"]["api_key_env"]
    config["providers"]["deepseek"]["api_key"] = "invalid-private-fixture"
    with pytest.raises(ValueError, match="api_key_env") as err:
        LLMRouter(config_path=write_config(tmp_path, config), mock_mode=True, log_dir=tmp_path)
    assert "invalid-private-fixture" not in str(err.value)


def test_missing_credentials_fail_without_transport_or_secret_values(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("QWEN_API_KEY", "your_placeholder")
    monkeypatch.setenv("DOUBAO_API_KEY", "unrelated-private-fixture")
    sdk = MagicMock()
    monkeypatch.setattr(model_adapters, "OpenAI", sdk)
    router = LLMRouter(mock_mode=False, log_dir=tmp_path)
    with pytest.raises(ModelCallError, match="DEEPSEEK_API_KEY.*QWEN_API_KEY") as err:
        router.complete("primary_reviewer", [])
    assert "unrelated-private-fixture" not in str(err.value)
    assert "your_placeholder" not in str(err.value)
    assert router.spent_cny == router.call_count == 0
    sdk.assert_not_called()


@pytest.mark.parametrize("option", ["max_tokens", "n", "messages", "model"])
def test_model_options_cannot_override_accounted_request(tmp_path, config, option):
    config["models"]["deepseek"]["provider_options"] = {option: 2}
    with pytest.raises(ValueError, match="model settings"):
        LLMRouter(config_path=write_config(tmp_path, config), mock_mode=True, log_dir=tmp_path)


def test_model_metadata_cannot_draw_from_credential_environment(tmp_path, config):
    config["models"]["deepseek"]["model_env"] = config["providers"]["qwen"]["api_key_env"]
    with pytest.raises(ValueError, match="Credential environment"):
        LLMRouter(config_path=write_config(tmp_path, config), mock_mode=True, log_dir=tmp_path)


def test_invalid_token_limit_fails_before_reservation(tmp_path):
    router = LLMRouter(mock_mode=True, log_dir=tmp_path)
    with pytest.raises(ValueError, match="positive integer"):
        router.complete("challenger", [], max_tokens=float("nan"))
    assert router.call_count == 0 and router.remaining_budget_cny == router.max_budget_cny


def test_fallback_budget_rejection_logs_both_providers(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "")
    monkeypatch.setenv("QWEN_API_KEY", "offline-fixture")
    router = LLMRouter(mock_mode=False, max_budget_cny=0, log_dir=tmp_path)
    with pytest.raises(BudgetExceededError):
        router.complete("primary_reviewer", [])
    entry = json.loads(next(tmp_path.glob("audit*.jsonl")).read_text(encoding="utf-8"))
    assert entry["status"] == "budget_exceeded"
    assert (entry["requested_provider"], entry["used_provider"], entry["used_fallback"]) == ("deepseek", "qwen", True)
    assert router.call_count == 0


def test_reported_usage_above_cap_is_charged_and_stops_retries(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "offline-fixture")
    router = LLMRouter(mock_mode=False, max_budget_cny=0.01, log_dir=tmp_path)
    transport = MagicMock(return_value=("{}", {}, 10_000, 1, "deepseek-chat"))
    monkeypatch.setattr(router, "_live_completion", transport)
    with pytest.raises(BudgetExceededError, match="Reported usage"):
        router.complete("primary_reviewer", [])
    assert router.spent_cny == router.estimate_cost_cny("deepseek", 10_000, 1) > router.max_budget_cny
    assert router.remaining_budget_cny == 0
    entry = json.loads(next(tmp_path.glob("audit*.jsonl")).read_text(encoding="utf-8"))
    assert entry["status"] == "budget_exceeded_usage" and entry["cost_cny"] == router.spent_cny
    assert entry["prompt_tokens"] == 10_000 and router.role_providers_used == {}
    with pytest.raises(BudgetExceededError):
        router.complete("primary_reviewer", [])
    transport.assert_called_once()
