"""OpenAI 兼容多模型路由底座（支持 MOCK_MODE、Qwen 诚实降级与硬预算熔断）。"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from threading import Lock
import time
from typing import Any, Dict, List, Optional, Set, Tuple

from dotenv import load_dotenv
from pydantic import Field, TypeAdapter, ValidationError
import yaml

from core.model_adapters import ADAPTERS, ModelConfig, ProviderConfig
from core.schema import StrictModel
from core.security import resolve_safe_path, sandbox_root

REPO_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_CONFIG = REPO_ROOT / "configs/models.yaml"


class BudgetExceededError(RuntimeError):
    """预算硬上限熔断异常。"""


class ModelCallError(RuntimeError):
    """A provider failed or returned an unusable payload; messages omit provider content."""


class LLMResponse(StrictModel):
    role: str
    requested_provider: str
    used_provider: str
    model: str
    content: str
    parsed_json: Optional[Dict[str, Any]] = None
    used_fallback: bool = False
    mock_mode: bool = True
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    cost_cny: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)


class LLMRouter:
    """统一多模型路由器：支持离线 Mock、超时重试、Qwen 降级、预算硬熔断与脱敏审计日志。"""

    def __init__(
        self,
        config_path: str | Path = _DEFAULT_CONFIG,
        log_dir: str | Path = REPO_ROOT / "workspace/outputs/logs",
        mock_mode: Optional[bool] = None,
        max_budget_cny: Optional[float] = None,
        timeout_seconds: Optional[float] = None,
        max_retries: Optional[int] = None,
        simulate_primary_failure_roles: Optional[Set[str]] = None,
    ) -> None:
        load_dotenv(REPO_ROOT / ".env", override=False)

        self.config_path = Path(config_path)
        try:
            self.config: Dict[str, Any] = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        except yaml.YAMLError:
            raise ValueError("Invalid model gateway YAML") from None
        if not isinstance(self.config, dict):
            raise ValueError("Expected a mapping in model gateway YAML")
        catalog = self.config
        if "providers" not in catalog and "models" not in catalog:
            # Existing role-only configurations inherit the shipped model catalog.
            catalog = yaml.safe_load(_DEFAULT_CONFIG.read_text(encoding="utf-8"))
        try:
            self.providers = TypeAdapter(Dict[str, ProviderConfig]).validate_python(catalog["providers"])
            self.models = TypeAdapter(Dict[str, ModelConfig]).validate_python(catalog["models"])
        except (KeyError, ValidationError):
            # ValidationError can contain unredacted configuration values.
            raise ValueError("Invalid providers/models configuration (check api_key_env and model settings)") from None
        if any(provider.adapter not in ADAPTERS for provider in self.providers.values()):
            raise ValueError("Unknown model gateway adapter")
        if any(model.provider not in self.providers for model in self.models.values()):
            raise ValueError("Unknown provider in model configuration")
        key_envs = {provider.api_key_env for provider in self.providers.values()}
        if any(
            model.model_env in key_envs or model.model in key_envs for model in self.models.values()
        ) or any(provider.base_url_env in key_envs for provider in self.providers.values()):
            raise ValueError("Credential environment variables cannot supply model metadata")
        self.roles_cfg: Dict[str, Any] = self.config.get("roles", {})
        self.pricing_cfg: Dict[str, Dict[str, float]] = self.config.get("pricing_cny_per_1k_tokens", {})
        workflow_cfg = self.config.get("workflow", {})

        if mock_mode is None:
            env_mock = os.getenv("MOCK_MODE", "true").strip().lower()
            self.mock_mode = env_mock not in ("0", "false", "no")
        else:
            self.mock_mode = mock_mode

        if max_budget_cny is None:
            env_budget = os.getenv("MAX_TASK_BUDGET_CNY")
            if env_budget is not None:
                self.max_budget_cny = float(env_budget)
            else:
                self.max_budget_cny = float(workflow_cfg.get("max_task_budget_cny", 1.0))
        else:
            self.max_budget_cny = float(max_budget_cny)

        if not math.isfinite(self.max_budget_cny) or self.max_budget_cny < 0:
            raise ValueError("Budget must be finite and non-negative")
        if any(not math.isfinite(float(rate)) or float(rate) < 0
               for rates in self.pricing_cfg.values() for rate in rates.values()):
            raise ValueError("Pricing must be finite and non-negative")
        if timeout_seconds is not None and (not math.isfinite(timeout_seconds) or timeout_seconds <= 0):
            raise ValueError("timeout_seconds must be finite and positive")
        if max_retries is not None and max_retries < 0:
            raise ValueError("max_retries must be non-negative")
        self._lock = Lock()
        self._reserved_cny = 0.0
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.log_dir = sandbox_root(log_dir)
        self.simulate_primary_failure_roles: Set[str] = set(simulate_primary_failure_roles or set())

        self.spent_cny: float = 0.0
        self.call_count: int = 0
        self.role_providers_used: Dict[str, str] = {}
        self._role_models_used: Dict[str, str] = {}

    @property
    def remaining_budget_cny(self) -> float:
        return max(0.0, self.max_budget_cny - self.spent_cny - self._reserved_cny)

    @property
    def model_diversity_lost(self) -> bool:
        """若初审与反方实际落到同一 provider（如同时降级为 qwen），返回 True。"""
        primary = self.role_providers_used.get("primary_reviewer")
        challenger = self.role_providers_used.get("challenger")
        if not primary or not challenger:
            return False
        model = self._role_models_used.get("primary_reviewer")
        return primary == challenger or bool(model and model == self._role_models_used.get("challenger"))

    def estimate_cost_cny(
        self,
        provider: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> float:
        rates = self.pricing_cfg.get(provider, {"input": 0.002, "output": 0.008})
        cost = (prompt_tokens / 1000.0) * float(rates.get("input", 0.002)) + (
            completion_tokens / 1000.0
        ) * float(rates.get("output", 0.008))
        return round(cost, 8)

    def estimate_reserved_cost_cny(
        self,
        provider: str,
        messages: List[Dict[str, str]],
        max_tokens: int = 512,
    ) -> float:
        """保守预估本次请求成本用于调用前预算熔断。"""
        # Byte-token upper estimate for the supplied messages, including chat framing.
        est_prompt_tokens = 64 + sum(
            32 + sum(len(str(v).encode("utf-8")) for v in m.values()) for m in messages
        )
        model = self.models[self._resolve_model_key(provider)]
        if model.provider_options or (model.response_format and model.response_format != {"type": "json_object"}):
            # A JSON schema or provider extension can add input tokens as well.
            est_prompt_tokens += len(json.dumps([model.response_format, model.provider_options]).encode("utf-8"))
        return self.estimate_cost_cny(model.provider, est_prompt_tokens, max_tokens)

    def _resolve_model_key(self, reference: str) -> str:
        if reference in self.models:
            return reference
        # A legacy provider name can select its sole configured model.
        candidates = [key for key, model in self.models.items() if model.provider == reference]
        if len(candidates) == 1:
            return candidates[0]
        raise ValueError("Unknown or ambiguous model route in models.yaml")

    def _role_models(self, role: str, provider_override: Optional[str] = None) -> List[str]:
        if provider_override is not None:
            return [self._resolve_model_key(provider_override)]
        entry = self.roles_cfg.get(role, {})
        primary = entry.get("model", entry.get("provider"))
        if not primary:
            raise ValueError("Role is not configured with an LLM model in models.yaml")
        routes = [self._resolve_model_key(primary)]
        fallback = entry.get("fallback_model", entry.get("fallback"))
        if role != "final_reviewer" and fallback:
            fallback_key = self._resolve_model_key(fallback)
            if fallback_key != routes[0]:
                routes.append(fallback_key)
        return routes

    def _check_budget_or_raise(
        self, reserved_cost: float, role: str, requested_provider: str, provider: str, used_fallback: bool,
    ) -> None:
        if (not math.isfinite(self.max_budget_cny) or not math.isfinite(reserved_cost)
                or self.spent_cny > self.max_budget_cny
                or reserved_cost > self.remaining_budget_cny + 1e-12):
            self._append_audit_log(
                role=role,
                requested_provider=requested_provider,
                used_provider=provider,
                model="",
                used_fallback=used_fallback,
                prompt_tokens=0,
                completion_tokens=0,
                cost_cny=0.0,
                latency_ms=0.0,
                status="budget_exceeded",
            )
            raise BudgetExceededError(
                f"Budget exceeded for role='{role}' provider='{provider}': "
                f"remaining={self.remaining_budget_cny:.6f}, request_reservation={reserved_cost:.6f}"
            )

    def check_live_configuration(self, roles: List[str]) -> None:
        for role in roles:
            self._require_credentials(self._role_models(role))

    def _require_credentials(self, model_keys: List[str]) -> None:
        providers = [self.providers[self.models[key].provider] for key in model_keys]
        if not any(provider.api_key() for provider in providers):
            names = ", ".join(dict.fromkeys(provider.api_key_env for provider in providers))
            raise ModelCallError(f"No configured API key (check environment variables {names})")

    def _mock_completion(
        self,
        role: str,
        provider: str,
        messages: List[Dict[str, str]],
        expect_json: bool,
        mock_payload: Optional[Dict[str, Any]] = None,
    ) -> Tuple[str, Optional[Dict[str, Any]], int, int]:
        if mock_payload is not None:
            payload = mock_payload
        else:
            payload = {
                "status": "ok",
                "role": role,
                "provider": provider,
                "mock": True,
                "message": f"Mock response from {provider} for {role}",
            }
        content = json.dumps(payload, ensure_ascii=False) if expect_json else str(payload["message"])
        prompt_tokens = max(32, sum(len(m.get("content", "")) for m in messages) // 4 + 16)
        completion_tokens = max(16, len(content) // 4 + 8)
        return content, (payload if expect_json else None), prompt_tokens, completion_tokens

    def _live_completion(
        self,
        model_key: str,
        messages: List[Dict[str, str]],
        expect_json: bool,
        max_tokens: int,
        temperature: Optional[float],
    ) -> Tuple[str, Optional[Dict[str, Any]], Optional[int], Optional[int], str]:
        model = self.models[model_key]
        provider = self.providers[model.provider]
        return ADAPTERS[provider.adapter].complete(
            provider, model, messages, expect_json, max_tokens, temperature, self.timeout_seconds
        )

    def _append_audit_log(
        self,
        *,
        role: str,
        requested_provider: str,
        used_provider: str,
        model: str,
        used_fallback: bool,
        prompt_tokens: int,
        completion_tokens: int,
        cost_cny: float,
        latency_ms: float,
        status: str,
    ) -> None:
        """向 `workspace/outputs/logs/audit_YYYYMMDD.jsonl` 写入脱敏审计日志（严禁密钥或原始数据行）。"""
        self.log_dir.mkdir(parents=True, exist_ok=True)
        today = datetime.now(timezone.utc).strftime("%Y%m%d")
        log_file = resolve_safe_path(self.log_dir / f"audit_{today}.jsonl", [self.log_dir])
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "role": role,
            "requested_provider": requested_provider,
            "used_provider": used_provider,
            "model": model,
            "used_fallback": used_fallback,
            "mock_mode": self.mock_mode,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cost_cny": cost_cny,
            "spent_cny_total": round(self.spent_cny, 8),
            "latency_ms": round(latency_ms, 2),
            "status": status,
        }
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def complete(
        self,
        role: str,
        messages: List[Dict[str, str]],
        *,
        expect_json: bool = True,
        max_tokens: int = 512,
        temperature: Optional[float] = None,
        provider_override: Optional[str] = None,
        mock_payload: Optional[Dict[str, Any]] = None,
    ) -> LLMResponse:
        """按角色执行模型调用：预算预检 -> 主力调用 -> 失败自动降级 Qwen -> 脱敏审计日志。"""
        routes = self._role_models(role, provider_override)
        primary_provider = self.models[routes[0]].provider
        if type(max_tokens) is not int or max_tokens <= 0:
            raise ValueError("max_tokens must be a positive integer")

        if not self.mock_mode:
            self._require_credentials(routes)
        for model_key in routes:
            model_config = self.models[model_key]
            provider = model_config.provider
            provider_config = self.providers[provider]
            if not self.mock_mode and not provider_config.api_key():
                continue
            retries = provider_config.max_retries if self.max_retries is None else self.max_retries
            attempts = 1 if self.mock_mode or role == "final_reviewer" else 1 + retries
            used_fallback = model_key != routes[0]
            for _ in range(attempts):
                reserved = self.estimate_reserved_cost_cny(model_key, messages, max_tokens)
                with self._lock:
                    self._check_budget_or_raise(reserved, role, primary_provider, provider, used_fallback)
                    self._reserved_cny += reserved

                started = time.perf_counter()
                cost = reserved
                status = "failed_reserved"
                p_tok = c_tok = None
                model = model_config.model_id()
                try:
                    if self.mock_mode:
                        if not used_fallback and role in self.simulate_primary_failure_roles:
                            cost = 0.0
                            raise ModelCallError("Simulated failure")
                        content, parsed, p_tok, c_tok = self._mock_completion(
                            role, provider, messages, expect_json, mock_payload
                        )
                        c_tok = min(c_tok, max_tokens)
                    else:
                        content, parsed, p_tok, c_tok, model = self._live_completion(
                            model_key, messages, expect_json, max_tokens, temperature
                        )
                    if p_tok is not None and c_tok is not None and min(p_tok, c_tok) >= 0:
                        cost = self.estimate_cost_cny(provider, p_tok, c_tok)
                        status = "ok"
                    else:
                        status = "ok_reserved"
                except Exception:
                    # Never expose raw provider errors, which may include URLs, keys or prompt fragments.
                    continue
                finally:
                    latency = (time.perf_counter() - started) * 1000
                    with self._lock:
                        self._reserved_cny = round(self._reserved_cny - reserved, 8)
                        self.spent_cny = round(self.spent_cny + cost, 8)
                        self.call_count += 1
                        if status.startswith("ok"):
                            if self.spent_cny + self._reserved_cny > self.max_budget_cny + 1e-12:
                                # Keep actual provider usage in the ledger even when it exceeds its reservation.
                                status = "budget_exceeded_usage"
                            else:
                                self.role_providers_used[role] = provider
                                self._role_models_used[role] = model
                        self._append_audit_log(
                            role=role, requested_provider=primary_provider, used_provider=provider,
                            model=model, used_fallback=used_fallback,
                            prompt_tokens=p_tok or 0, completion_tokens=c_tok or 0, cost_cny=cost,
                            latency_ms=latency, status=status,
                        )
                if status == "budget_exceeded_usage":
                    raise BudgetExceededError("Reported usage exceeded the available task budget")
                return LLMResponse(
                    role=role, requested_provider=primary_provider, used_provider=provider, model=model,
                    content=content, parsed_json=parsed, used_fallback=used_fallback,
                    mock_mode=self.mock_mode, prompt_tokens=p_tok or 0, completion_tokens=c_tok or 0,
                    cost_cny=cost, latency_ms=round(latency, 2),
                )

        raise ModelCallError(f"No usable model response for role '{role}' (check provider settings and audit log)")
