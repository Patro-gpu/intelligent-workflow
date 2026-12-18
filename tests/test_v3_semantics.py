import json
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from pydantic import ValidationError

from core.claim_semantics import HostPlan, comparison
from core.llm_router import LLMRouter
from skills.skill_1_data_profiler.skill import build_default_registry
from workflows.cli import main
from workflows.state_machine import AuditWorkflowRunner


@pytest.fixture
def table():
    with TemporaryDirectory(dir=Path("workspace/inputs")) as folder:
        path = Path(folder) / "period.csv"
        path.write_text("本期营收,基期营收,其他\n110,100,999\n")
        yield path


@pytest.mark.parametrize("text,actual,expected", [
    ("营收同比增长至少10%", "10", True), ("营收同比增长低于10%", "10", False),
    ("营收增长超过10%", "10", False), ("营收增长≤10%", "10", True),
    ("营收增长约2%", "1.5", True), ("营收增长约2.0%", "1.5", False),
    ("营收增长约2%", "2.5", False), ("营收增长2%", "2.01", False),
    ("营收下降至少5%", "-6", True), ("营收增长率为-2%", "-2", True),
])
def test_boundaries(text, actual, expected):
    assert comparison(text).matches(Decimal(actual)) is expected


def run(path, text, **kwargs):
    result = AuditWorkflowRunner(router=LLMRouter(mock_mode=True)).run(
        data_path=path, raw_claim=text, persist_outputs=False, **kwargs)
    assert result["verdict"].invariants_passed
    assert result["trace"][-1]["stage"] == "FINALIZE"
    return result["verdict"].status.value


def plan(path, text):
    return dict(dataset_hash=build_default_registry().register_table(path).dataset_hash,
                raw_text=text, base_col_id="col_02", current_col_id="col_01")


def test_host_no_model(table, monkeypatch, capsys):
    def fail(*args, **kwargs):
        pytest.fail("Unexpected model request")
    monkeypatch.setattr(LLMRouter, "complete", fail)
    claim = "营收同比增长至少10%"
    args = ["audit", "--data", str(table), "--claim", claim, "--host-plan",
            json.dumps(plan(table, claim)), "--json-verdict"]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "verified"
    with pytest.raises(SystemExit):
        main(args + ["--live"])


def test_reject_untrusted_plan(table):
    text = "营收增长低于10%"
    valid = plan(table, text)
    for override in [dict(final_status="verified"), dict(current_col_id="col_02"),
                     dict(group_col_id="col_03"), dict(base_col_id="../x")]:
        with pytest.raises(ValidationError):
            HostPlan(**{**valid, **override})
    for override in [dict(dataset_hash="0"*64), dict(raw_text="营收增长至少10%"),
                     dict(base_col_id="col_01", current_col_id="col_02"), dict(base_col_id="col_03")]:
        with pytest.raises(ValueError):
            run(table, text, host_plan=HostPlan(**{**valid, **override}))


@pytest.mark.parametrize("text", ["营收增长至少5%且不足10%", "2025年营收增长10%", "营收增长10个百分点",
                                  "订单增长10%", "营收增长不低于约10%"])
def test_unsupported_claim(table, text):
    assert run(table, text) == "insufficient"


def test_points_and_denominator(table):
    table.write_text("base_conversion_rate_pct,current_conversion_rate_pct\n10,12\n")
    assert run(table, "转化率提升2个百分点") == "verified"
    assert run(table, "转化率提升20%") == "insufficient"
    table.write_text("基期营收,本期营收\n0,12\n")
    assert run(table, "营收增长至少10%") == "insufficient"


def test_workday_directions(table):
    table.write_text("group,orders,other\n" + "1,3,8\n0,10,9\n1,4,8\n0,11,9\n" * 10)
    text = "非工作日的每小时平均租车订单量高于工作日。"
    assert run(table, text) == "insufficient"
    context = "group:1=工作日,0=非工作日"
    host = HostPlan(dataset_hash=plan(table, text)["dataset_hash"], raw_text=text,
                    group_col_id="col_01", target_col_id="col_02")
    assert run(table, text, context_notes=context, host_plan=host) == "verified"
    assert run(table, "工作日的每小时平均租车订单量高于非工作日。", context_notes=context) == "contradicted"
    assert run(table, text, context_notes="group:0=工作日,1=非工作日") == "contradicted"


def test_host_disambiguates_registered_group(table):
    table.write_text("渠道,地区,订单量\n" + "线上组,北,3\n线下组,南,10\n线上组,南,4\n线下组,北,11\n" * 10)
    text = "线上组的平均订单量低于线下组。"
    assert run(table, text) == "insufficient"
    host = HostPlan(dataset_hash=plan(table, text)["dataset_hash"], raw_text=text,
                    group_col_id="col_01", target_col_id="col_03")
    assert run(table, text, host_plan=host) == "verified"
    wrong = host.model_copy(update={"group_col_id": "col_02"})
    assert run(table, text, host_plan=wrong) == "insufficient"
