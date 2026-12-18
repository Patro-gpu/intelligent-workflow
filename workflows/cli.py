#!/usr/bin/env python3
"""《数证 Audit》主工作流 `/audit` 命令行入口。

示例：
    python -m workflows.cli audit \
        --data data/fixtures/case_03_promo_confounding.csv \
        --claim "发放消费券使商户订单增加了 48 单。" \
        --trace --budget 1.0
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.claim_semantics import HostPlan  # noqa: E402
from core.llm_router import LLMRouter  # noqa: E402
from workflows.state_machine import AuditWorkflowRunner  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Shuzheng Audit bounded state-machine CLI (/audit).")
    subparsers = parser.add_subparsers(dest="command", required=True)

    audit_p = subparsers.add_parser("audit", help="Audit a business claim against a CSV or XLSX dataset.")
    audit_p.add_argument("--data", required=True, help="Path to CSV/XLSX inside allowed read roots")
    audit_p.add_argument("--sheet", default=None, help="Optional worksheet name for .xlsx input (default: first sheet)")
    audit_p.add_argument("--claim", required=True, help="Natural-language claim to verify")
    audit_p.add_argument("--host-plan", help="Inline JSON column binding for offline host execution")
    audit_p.add_argument("--json-verdict", action="store_true", help="Emit only the verdict JSON on stdout")
    audit_p.add_argument("--context", default="", help="Optional context notes")
    audit_p.add_argument("--budget", type=float, default=None, help="Optional lower task budget in CNY")
    audit_p.add_argument("--trace", action="store_true", help="Print execution trace summary")
    audit_p.add_argument("--enable-final-judge", action="store_true", help="Enable optional blinded final judge")
    audit_p.add_argument("--export-docx", action="store_true", default=False, help="Also export Word report.docx")
    audit_p.add_argument("--live", action="store_true", help="Use live LLM APIs (default: MOCK_MODE=true)")
    audit_p.add_argument("--run-id", default=None, help="Optional run identifier")

    args = parser.parse_args(argv)
    if args.command == "audit":
        host = None
        if args.host_plan is not None:
            if args.live or args.enable_final_judge:
                parser.error("Host mode is offline only")
            try:
                host = HostPlan.model_validate_json(args.host_plan)
            except ValueError:
                parser.error("Invalid host plan")
        if args.json_verdict and args.trace:
            parser.error("Use trace.json for the full trace in JSON mode")
        router = LLMRouter(mock_mode=not args.live)
        runner = AuditWorkflowRunner(
            router=router,
            final_judge_enabled=args.enable_final_judge,
        )
        try:
            result = runner.run(
                host_plan=host,
                data_path=args.data,
                raw_claim=args.claim,
                context_notes=args.context,
                sheet_name=args.sheet,
                run_id=args.run_id,
                budget_cny=args.budget,
                persist_outputs=True,
                export_docx=args.export_docx,
            )
        except ValueError:
            if host:
                parser.error("Host plan or audit input rejected")
            raise
        verdict = result["verdict"]
        if args.json_verdict:
            print(verdict.model_dump_json())
            return 0
        print(result["report_markdown"])
        if args.trace:
            print("\n=== Execution Trace ===")
            print(json.dumps(result["trace"], indent=2, ensure_ascii=False))
        docx_note = f" | DOCX: {result['docx_path']}" if result.get("docx_path") else ""
        print(f"\nOutputs saved to: {result['output_dir']}{docx_note} | Verdict: {verdict.status.value}")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
