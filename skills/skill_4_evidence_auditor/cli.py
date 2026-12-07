#!/usr/bin/env python3
"""Skill 4 独立命令行入口（`/report` 风格）。

同时支持：
1. 独立通用输入模式：轻量指标核验证据 JSON 或 CSV 清单（脱离团队主工作流即可独立复用）；
2. 完整状态包模式：包含 `claim_spec` 与 `workflow_state` 的 JSON 文件（100% 向后兼容）。

示例：
    python -m skills.skill_4_evidence_auditor.cli report \
        --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.security import resolve_safe_path, sandbox_root  # noqa: E402
from skills.skill_4_evidence_auditor.skill import (  # noqa: E402
    build_audit_verdict,
    evaluate_evidence_rules,
    export_docx_report,
    load_audit_input,
    render_markdown_report,
)


OUTPUT_ROOT = REPO_ROOT / "workspace/outputs"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Skill 4: Deterministic verdict engine & evidence audit report CLI.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    rep = subparsers.add_parser("report", help="Run deterministic rule evaluation and render audit report.")
    rep.add_argument(
        "--input",
        required=True,
        help="Path to standalone evidence JSON/CSV or full {claim_spec, workflow_state} bundle JSON",
    )
    rep.add_argument("--output", default=None, help="Markdown report path relative to workspace/outputs")
    rep.add_argument("--json-verdict", action="store_true", help="Print AuditVerdict JSON instead of Markdown")
    rep.add_argument(
        "--export-docx",
        action="store_true",
        default=False,
        help="Also export a formatted Word (.docx) audit report (default: off)",
    )
    rep.add_argument("--docx-output", default=None, help="Optional Word report path relative to workspace/outputs")

    args = parser.parse_args(argv)
    if args.command == "report":
        claim_spec, state = load_audit_input(args.input)

        evaluated = evaluate_evidence_rules(claim_spec, state)
        verdict = build_audit_verdict(claim_spec, evaluated)

        if args.json_verdict:
            text = verdict.model_dump_json(indent=2)
        else:
            text = render_markdown_report(claim_spec, verdict, evaluated)

        root = sandbox_root(OUTPUT_ROOT)
        out_path: Path | None = None
        if args.output:
            out_path = resolve_safe_path(root / args.output, [root])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(text, encoding="utf-8")
        else:
            print(text)

        if args.export_docx:
            if args.docx_output:
                docx_path = resolve_safe_path(root / args.docx_output, [root])
            elif out_path is not None:
                docx_path = resolve_safe_path(out_path.with_suffix(".docx"), [root])
            else:
                safe_run = "".join(ch for ch in evaluated.run_id if ch.isalnum() or ch in ("-", "_")) or "standalone"
                docx_path = resolve_safe_path(root / safe_run / "report.docx", [root])
            saved = export_docx_report(claim_spec, verdict, evaluated, docx_path)
            print(f"\nWord audit report exported to: {saved}", file=sys.stderr if args.json_verdict else sys.stdout)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
