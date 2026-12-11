"""Phase 1–3 回归测试：跨平台 Skill、独立通用模式、.xlsx/.docx OA 办公流与真实脱敏案例。"""

from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pandas as pd
import pytest

from core.office_io import read_xlsx_to_dataframe, write_dataframe_to_xlsx
from core.schema import EvidenceRecord, WorkflowState
from core.security import DatasetRegistry, SecurityError
from openclaw.install_skills import (
    ALLOWED_FRONTMATTER_KEYS,
    SKILL_DIRS,
    SKILL_NAME_PATTERN,
    discover_skill_sources,
    main as install_skills_main,
    parse_skill_frontmatter,
    sync_skills,
)
from skills.skill_1_data_profiler.cli import main as skill_1_cli_main
from skills.skill_1_data_profiler.skill import inspect_dataset
from skills.skill_2_stat_mcp.cli import main as skill_2_cli_main
from skills.skill_3_claim_planner.cli import main as skill_3_cli_main
from skills.skill_3_claim_planner.skill import freeze_claim
from skills.skill_4_evidence_auditor.cli import main as skill_4_cli_main
from skills.skill_4_evidence_auditor.skill import (
    build_audit_verdict,
    evaluate_evidence_rules,
    load_audit_input,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = REPO_ROOT / "data/fixtures"


def test_all_four_skills_have_valid_skill_md_frontmatter() -> None:
    sources = discover_skill_sources()
    assert len(sources) == 4
    # Ensure no mismatched underscore-directory SKILL.md duplicates remain under skills/
    assert not list((REPO_ROOT / "skills").glob("*/SKILL.md"))

    for skill_name, src_dir in sources:
        skill_md = src_dir / "SKILL.md"
        text = skill_md.read_text(encoding="utf-8")
        frontmatter, line_count = parse_skill_frontmatter(skill_md)

        assert frontmatter["name"] == skill_name == src_dir.name
        assert SKILL_NAME_PATTERN.fullmatch(skill_name)
        assert set(frontmatter.keys()).issubset(ALLOWED_FRONTMATTER_KEYS)
        assert line_count <= 500
        assert "/Users/" not in text and "C:\\Users\\" not in text
        # Positive & negative trigger boundary guidance must be present in Level-1 description
        desc = str(frontmatter["description"])
        assert "当用户" in desc and "不要用于" in desc


def test_preview_without_target_is_read_only(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert install_skills_main(["--dry-run"]) == 0
    plan = capsys.readouterr().out
    assert plan.count("dry_run_copy") == 4 and str(tmp_path / ".openclaw" / "skills") in plan
    with pytest.raises(SystemExit) as exc:
        install_skills_main([])
    assert exc.value.code == 2
    assert not (tmp_path / ".openclaw").exists()


def test_openclaw_install_skills_dry_run_and_sync(tmp_path: Path) -> None:
    target = tmp_path / "openclaw_skills"
    dry_actions = sync_skills(target, dry_run=True)
    assert len(dry_actions) == len(SKILL_DIRS)
    assert all(a["action"] == "dry_run_copy" for a in dry_actions)
    assert not target.exists()

    real_actions = sync_skills(target, dry_run=False)
    assert all(a["action"] == "copy" for a in real_actions)
    for name in SKILL_DIRS:
        synced_md = target / name / "SKILL.md"
        assert synced_md.is_file()
        fm, _ = parse_skill_frontmatter(synced_md)
        assert fm["name"] == name
        source_examples = REPO_ROOT / ".agents/skills" / name / "examples"
        for example in source_examples.glob("*.json"):
            assert (target / name / "examples" / example.name).read_bytes() == example.read_bytes()

    skip_actions = sync_skills(target, dry_run=False, force=False)
    assert all(a["action"] == "skip_exists" for a in skip_actions)

    force_actions = sync_skills(target, dry_run=False, force=True)
    assert all(a["action"] == "overwrite_copy" for a in force_actions)


def test_skill_4_standalone_json_and_csv_and_docx_export(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    example_json = REPO_ROOT / ".agents/skills/shuzheng-evidence-auditor/examples/standalone_evidence.json"
    claim_spec, state = load_audit_input(example_json)
    evaluated = evaluate_evidence_rules(claim_spec, state)
    verdict = build_audit_verdict(claim_spec, evaluated)
    assert verdict.status.value == "contradicted"
    assert verdict.invariants_passed is True

    # CLI standalone JSON + --export-docx (within sandboxed OUTPUT_ROOT)
    monkeypatch.setattr("skills.skill_4_evidence_auditor.cli.OUTPUT_ROOT", tmp_path)
    md_out = tmp_path / "standalone_report.md"
    docx_out = tmp_path / "standalone_report.docx"
    rc = skill_4_cli_main(
        [
            "report",
            "--input",
            str(example_json),
            "--output",
            "standalone_report.md",
            "--export-docx",
            "--docx-output",
            "standalone_report.docx",
        ]
    )
    assert rc == 0
    assert md_out.is_file()
    assert docx_out.is_file()
    with zipfile.ZipFile(docx_out, "r") as zf:
        assert "word/document.xml" in zf.namelist()
        doc_xml = zf.read("word/document.xml").decode("utf-8")
        assert "CONTRADICTED" in doc_xml
        assert "ev_standalone_stratified" in doc_xml

    # Standalone CSV input mode
    csv_in = tmp_path / "evidence_list.csv"
    pd.DataFrame(
        [
            {
                "claim_id": "claim_csv_01",
                "claim_text": "促销使订单方向显著上升。",
                "claim_type": "direction",
                "metric": "orders_mean_diff",
                "direction": "increase",
                "tool_id": "sensitivity_check",
                "scope_id": "global",
                "sample_size": 80,
                "result_json": json.dumps({"baseline_diff": 60.0, "adjusted_diff": 16.0}),
                "limitations": "5% 缩尾后衰减超 50%",
            }
        ]
    ).to_csv(csv_in, index=False)
    c_csv, s_csv = load_audit_input(csv_in)
    v_csv = build_audit_verdict(c_csv, evaluate_evidence_rules(c_csv, s_csv))
    assert v_csv.status.value == "limited"


def test_xlsx_security_isolation_sheet_selection_and_formula_escape(tmp_path: Path) -> None:
    xlsx_path = FIXTURES / "case_09_ecommerce_ops_report.xlsx"
    assert xlsx_path.is_file()

    # 1. Skill 1 inspects .xlsx with sheet name and isolates suspicious header
    res = inspect_dataset(xlsx_path, sheet_name="Monthly_Ops")
    profile = res["profile"]
    assert profile["row_count"] == 120
    assert profile["col_count"] == 5
    assert [c["col_id"] for c in profile["columns"]] == ["col_01", "col_02", "col_03", "col_04", "col_05"]
    warnings_text = "\n".join(profile["quality_warnings"])
    assert "suspicious header isolated" in warnings_text
    assert "NaN" in warnings_text

    # 2. Missing sheet raises ValueError
    with pytest.raises(ValueError):
        inspect_dataset(xlsx_path, sheet_name="NonExistentSheet")

    # 3. Path traversal on .xlsx is blocked by DatasetRegistry
    registry = DatasetRegistry(allowed_roots=[FIXTURES])
    outside_xlsx = tmp_path / "outside.xlsx"
    write_dataframe_to_xlsx(pd.DataFrame([{"a": 1}]), outside_xlsx)
    with pytest.raises(SecurityError):
        registry.register_table(outside_xlsx)

    # 4. Formula-injection escaping on .xlsx export
    exported_xlsx = tmp_path / "safe_export.xlsx"
    write_dataframe_to_xlsx(
        pd.DataFrame([{"note": "=CMD|' /C calc'!A0", "val": 42}]),
        exported_xlsx,
        sheet_name="Evidence",
        sanitize_formulas=True,
    )
    reloaded = read_xlsx_to_dataframe(exported_xlsx, sheet_name="Evidence")
    assert str(reloaded.iloc[0]["note"]).startswith("'=")


@pytest.mark.parametrize("target,group", [("col_04", "col_03"), ("col_03", "col_02")])
def test_monthly_orders_rejects_wrong_treatment_or_metric(target, group):
    profile = DatasetRegistry([FIXTURES]).register_table(
        FIXTURES / "case_09_ecommerce_ops_report.xlsx", sheet_name="Monthly_Ops"
    )
    claim = freeze_claim("领券组月均订单高于未领券组")
    assert claim.metric == "monthly_orders_mean_diff"
    record = EvidenceRecord(
        evidence_id="ev", claim_id=claim.claim_id, dataset_hash=profile.dataset_hash,
        tool_id="group_compare", result={"target_col_id": target, "group_col_id": group, "diff": 60},
    )
    state = WorkflowState(run_id="audit", claim_id=claim.claim_id, dataset_hash=profile.dataset_hash,
                          evidence={"ev": record})
    result = evaluate_evidence_rules(claim, state, profile=profile)
    assert result.critical_gap and not result.core_supported


def test_real_anonymized_cases_end_to_end_and_docx(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from workflows.state_machine import AuditWorkflowRunner

    # Case 08: SKU outlier -> direction claim should be LIMITED
    runner_08 = AuditWorkflowRunner(output_root=tmp_path)
    res_08 = runner_08.run(
        data_path=FIXTURES / "case_08_ecommerce_sku_outlier.csv",
        raw_claim="品牌补贴组 SKU 的日均 GMV 显著高于未补贴组。",
        run_id="test_case_08",
        persist_outputs=True,
    )
    assert res_08["verdict"].status.value == "limited"
    assert res_08["verdict"].invariants_passed is True

    # Case 09: .xlsx multi-channel Simpson's paradox -> CONTRADICTED + report.docx
    runner_09 = AuditWorkflowRunner(output_root=tmp_path)
    res_09 = runner_09.run(
        data_path=FIXTURES / "case_09_ecommerce_ops_report.xlsx",
        sheet_name="Monthly_Ops",
        raw_claim="发放门店优惠券使月均订单增加了 60 单。",
        run_id="test_case_09",
        persist_outputs=True,
        export_docx=True,
    )
    assert res_09["verdict"].status.value == "contradicted"
    assert res_09["verdict"].invariants_passed is True
    assert res_09["docx_path"] is not None
    assert Path(res_09["docx_path"]).is_file()


def test_skill_3_cli_outputs_challenger_objections_on_xlsx(capsys: pytest.CaptureFixture[str]) -> None:
    rc = skill_3_cli_main(
        [
            "challenge",
            "--data",
            str(FIXTURES / "case_09_ecommerce_ops_report.xlsx"),
            "--sheet",
            "Monthly_Ops",
            "--claim",
            "发放门店优惠券使月均订单增加了 60 单。",
        ]
    )
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["claim_spec"]["claim_type"] == "causal"
    assert len(payload["challenger_objections"]) >= 1
    assert payload["planned_task_count"] >= 2

@pytest.mark.parametrize(("name", "cli"), [
    ("shuzheng-data-profiler", skill_1_cli_main),
    ("shuzheng-stat-mcp", skill_2_cli_main),
    ("shuzheng-claim-planner", skill_3_cli_main),
])
def test_packaged_example_matches_cli_excerpt(name, cli, capsys, monkeypatch):
    monkeypatch.chdir(REPO_ROOT)
    examples = REPO_ROOT / ".agents" / "skills" / name / "examples"
    arguments = json.loads((examples / "input.json").read_text(encoding="utf-8"))
    expected = json.loads((examples / "output.json").read_text(encoding="utf-8"))

    assert cli(arguments) == 0
    actual = json.loads(capsys.readouterr().out)
    for key, value in expected.items():
        if isinstance(value, dict):
            assert {field: actual[key][field] for field in value} == value
        else:
            assert actual[key] == value
