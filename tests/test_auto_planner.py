"""Tests for general Excel restricted auto-planning and plan-free blind_probe execution."""
from __future__ import annotations

import json
import os
import tempfile
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from workflows import auto_planner, blind_probe as blind, probe

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Local WorkBuddy file locking uses flock")


@pytest.fixture
def open_workbook(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(blind, "OUTPUT", tmp_path / "workspace/outputs")
    monkeypatch.setattr(probe, "REPO_ROOT", tmp_path)
    inputs = blind.REPO_ROOT / "workspace/inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=inputs) as tmp:
        path = inputs / os.path.basename(tmp) / "general.xlsx"

        def create(headers, rows, sheet_name="Data"):
            book = Workbook()
            sheet = book.active
            sheet.title = sheet_name
            sheet.append(headers)
            for row in rows:
                sheet.append(row)
            book.save(path)
            return path

        yield create


def test_open_ticket_inspect_and_filtered_sum_plan_via_real_stdio_mcp(open_workbook):
    wb = open_workbook(
        ["Date", "CreditInvoice", "LineAmountGBP"],
        [
            ("2026-03-01", 0, 100.50),
            ("2026-03-01", 0, 200.25),
            ("2026-03-01", 1, -30.00),
            ("2026-03-02", 0, 150.00),
            ("2026-03-02", 1, -20.50),
        ],
    )
    task_text = (
        "仅使用 Data 页。\n"
        "Q1 取消标记行(CreditInvoice=1)金额合计绝对值占非取消标记行(CreditInvoice=0)合计比例是否至少 15%？\n"
        "Q2 2026-03-01 净额是否比 2026-03-02 高至少 100 英镑？\n"
        "Q3 退款是否已实际支付给客户？"
    )
    ticket, package = blind.issue_open(wb, "Data", task_text, "OpenBilling")
    with ZipFile(package) as zf:
        assert zf.namelist() == ["TASK.txt", "data.xlsx"]
        txt = zf.read("TASK.txt").decode("utf-8")
        assert f"task_id={ticket}" in txt and "mode=open" in txt

    # Step 1: inspect_ticket is strictly read-only and creates no MCP run or started marker.
    schema = blind.inspect_ticket(ticket)
    assert schema["mode"] == "open"
    assert schema["rows"] == 5
    assert schema["plan_template"]["dataset_hash"] == schema["dataset_hash"]
    assert all("tool" in r and "args" in r for r in schema["plan_template"]["requests"])
    assert not (blind._session(ticket) / "started").exists()
    assert not list(blind.OUTPUT.glob("probe_*"))

    # Step 2: automatically generate a restricted Plan from schema + task_text (no pre-registration).
    scope, questions = auto_planner._split_task_text(task_text)
    planned = auto_planner.generate_restricted_plan(
        schema["dataset_hash"], schema["columns"], questions, scope_text=scope
    )
    assert "payment_or_settlement_record" in planned.missing_concepts
    assert len(planned.plan.requests) == 4
    assert all(r.tool == "aggregate" and r.args["metric"] == "sum" for r in planned.plan.requests)

    # Step 3: execute the restricted plan via real stdio MCP.
    result = blind.retrieve(ticket, plan=planned.plan, session_id="open-sess-1")
    assert result["reused"] is False
    sums = {
        json.dumps(r["args"]["filters"], sort_keys=True): r["result"]["exact_value"]
        for r in result["receipts"]
    }
    assert sums['{"col_02": 1}'] == pytest.approx(-50.5)
    assert sums['{"col_02": 0}'] == pytest.approx(450.75)
    assert sums['{"col_01": "2026-03-01"}'] == pytest.approx(270.75)
    assert sums['{"col_01": "2026-03-02"}'] == pytest.approx(129.5)

    # Same session + same plan deduplicates cleanly.
    same = blind.retrieve(ticket, plan=planned.plan, session_id="open-sess-1")
    assert same["reused"] is True and same["run"] == result["run"]

    # Same session + DIFFERENT plan is rejected without running MCP again.
    alt_plan = probe.Plan(
        dataset_hash=schema["dataset_hash"],
        requests=[probe.Probe(tool="inspect_data", args={})],
    )
    with pytest.raises(ValueError, match="Plan differs"):
        blind.retrieve(ticket, plan=alt_plan, session_id="open-sess-1")

    # Cross-session reuse invalidates the open ticket and blocks subsequent inspect/retrieve.
    with pytest.raises(ValueError, match="Cross-session"):
        blind.retrieve(ticket, plan=planned.plan, session_id="open-sess-2")
    with pytest.raises(ValueError, match="invalidated"):
        blind.inspect_ticket(ticket)
    assert len(list(blind.OUTPUT.glob("probe_*"))) == 1


def test_open_ticket_rejects_illegal_plans_and_missing_plan(open_workbook):
    wb = open_workbook(["Group", "Revenue", "Area"], [("A", 10, "N"), ("B", 20, "S")])
    ticket, _ = blind.issue_open(wb, "Data", "Q1 Revenue 均值对比？", "BadPlan")
    schema = blind.inspect_ticket(ticket)

    with pytest.raises(ValueError, match="requires a validated restricted plan"):
        blind.retrieve(ticket, session_id="s1")

    bad_plans = [
        # Unknown column
        {"dataset_hash": schema["dataset_hash"], "requests": [{"tool": "aggregate", "args": {"target_col_id": "col_99", "metric": "sum"}}]},
        # Filters on group_compare (forbidden)
        {"dataset_hash": schema["dataset_hash"], "requests": [{"tool": "group_compare", "args": {"target_col_id": "col_02", "group_col_id": "col_01", "filters": {"col_03": "N"}}}]},
        # Non-scalar filter value
        {"dataset_hash": schema["dataset_hash"], "requests": [{"tool": "aggregate", "args": {"target_col_id": "col_02", "metric": "sum", "filters": {"col_01": ["A"]}}}]},
        # Wrong dataset hash
        {"dataset_hash": "0" * 64, "requests": [{"tool": "inspect_data", "args": {}}]},
    ]
    for bad in bad_plans:
        with pytest.raises(blind.PlanFormatError):
            blind.retrieve(ticket, plan=bad, session_id="s1")
    assert not (blind._session(ticket) / "started").exists()
    assert not list(blind.OUTPUT.glob("probe_*"))


def test_open_ticket_with_inspect_data_in_plan_passes_verify_and_audit(open_workbook, tmp_path):
    from workbuddy.audit_sessions import audit_issued_tasks

    wb = open_workbook(["Group", "Amount"], [("A", 10), ("B", 25)])
    ticket, pkg = blind.issue_open(wb, "Data", "Q1 Amount 总和是多少？", "WithInspect")
    schema = blind.inspect_ticket(ticket)
    plan = {
        "dataset_hash": schema["dataset_hash"],
        "requests": [
            {"tool": "inspect_data", "args": {}},
            {"tool": "aggregate", "args": {"target_col_id": "col_02", "metric": "sum"}},
        ],
    }
    res = blind.retrieve(ticket, plan=plan, session_id="sess-insp")
    assert len(res["receipts"]) == 2
    assert res["receipts"][0]["result"]["row_count"] == 2
    assert res["receipts"][1]["result"]["exact_value"] == pytest.approx(35.0)

    idx = tmp_path / "issued.json"
    idx.write_text(json.dumps({"t1": {"package": str(pkg), "task_hash": blind.digest(ticket.encode())}}), encoding="utf-8")
    report = audit_issued_tasks([idx], output_root=blind.OUTPUT)
    assert report["tasks"][0]["status"] == "verified_first_run"
    assert report["tasks"][0]["errors"] == []


def test_auto_planner_handles_unseen_saas_workbook_with_stratification_and_sensitivity(open_workbook):
    wb = open_workbook(
        ["PlanTier", "Region", "MonthlySpend", "SupportTickets"],
        [
            ("Enterprise", "East", 5000, 12),
            ("Enterprise", "West", 5400, 10),
            ("Enterprise", "East", 99000, 15),
            ("Starter", "East", 800, 4),
            ("Starter", "West", 900, 5),
            ("Starter", "East", 850, 3),
        ],
    )
    task = (
        "每行一个 SaaS 客户。PlanTier 为 Enterprise 或 Starter，Region 为地区。\n"
        "Q1 按各地区分层等权计算，Enterprise 的 MonthlySpend 均值是否比 Starter 至少高 4000？\n"
        "Q2 对 MonthlySpend 做 5% 缩尾稳健性检验，组间差值是否仍稳定？\n"
        "Q3 Enterprise 客户的毛利率是否至少比 Starter 高 10 个百分点？"
    )
    planned = auto_planner.plan_workbook_task(wb, "Data", task)
    tools = [(r.tool, r.args) for r in planned.plan.requests]
    assert ("group_compare", {"target_col_id": "col_03", "group_col_id": "col_01", "metric": "mean", "stratify_col_id": "col_02"}) in tools
    assert ("sensitivity_check", {"target_col_id": "col_03", "group_col_id": "col_01", "method": "winsorize_5pct"}) in tools
    assert "margin_or_profit_field" in planned.missing_concepts


def test_auto_planner_generalizes_to_real4_workbooks_without_preregistration():
    """Verify general auto-planning reproduces valid restricted plans on real4-v1 if present."""
    from skills.skill_1_data_profiler.skill import REPO_ROOT

    s01 = REPO_ROOT / "workspace/inputs/real4-v1/S01.xlsx"
    if not s01.is_file():
        pytest.skip("Local real4-v1 workbooks not present")

    from workbuddy.issue_s01 import TASK as S01_TASK
    r1 = auto_planner.plan_workbook_task(s01, "Data", S01_TASK)
    t1 = [(r.tool, r.args) for r in r1.plan.requests]
    assert ("group_compare", {"target_col_id": "col_05", "group_col_id": "col_01", "metric": "mean"}) in t1
    assert ("group_compare", {"target_col_id": "col_03", "group_col_id": "col_01", "metric": "mean", "stratify_col_id": "col_02"}) in t1
    assert "margin_or_profit_field" in r1.missing_concepts

    for case, expected_missing in [
        ("S02", "gmv_or_order_amount_field"),
        ("S03", "payment_or_settlement_record"),
        ("S04", "unique_entity_identifier"),
    ]:
        wb = REPO_ROOT / f"workspace/inputs/real4-v1/{case}.xlsx"
        src = REPO_ROOT / f"workspace/outputs/real4-v1/任务包/{case}/A/任务.txt"
        lines = src.read_text(encoding="utf-8").splitlines()
        scope = [l for l in lines if l.startswith("数据范围")]
        qs = [l for l in lines if l.startswith(case + "Q")]
        res = auto_planner.plan_workbook_task(wb, "Data", "\n".join(scope + qs))
        assert expected_missing in res.missing_concepts
        if case == "S03":
            assert any(r.tool == "aggregate" and r.args["metric"] == "sum" and "filters" in r.args for r in res.plan.requests)
        else:
            metrics = {r.args.get("metric") for r in res.plan.requests if r.tool == "group_compare"}
            assert {"mean", "median"}.issubset(metrics)
