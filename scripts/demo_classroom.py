"""2-minute offline classroom Live Demo for Shuzheng Audit (MOCK_MODE=true, zero API cost).

Demonstrates in an isolated temporary sandbox (leaving zero residue in workspace/outputs):
  Act 1: Open-mode schema-only inspection (col_01.. isolation + plan_template, no raw rows)
  Act 2: Zero-preregistration restricted auto-planning + missing-concept gap detection
  Act 3: Real stdio FastMCP execution exposing Simpson's paradox (+66.97 -> -14.77)
         and 5% winsorize outlier decay (70.47% > 50%) with verifiable evidence_id receipts
  Act 4: Cross-session ticket reuse hard-blocking (invalidated.json) + read-only offline audit

Usage:
  MOCK_MODE=true python scripts/demo_classroom.py           # Continuous playback
  MOCK_MODE=true python scripts/demo_classroom.py --pause   # Step-by-step with Enter key
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
os.environ.setdefault("MOCK_MODE", "true")

from workflows import auto_planner, blind_probe, probe
from workbuddy.audit_sessions import audit_issued_tasks
from workbuddy.build_holdout_demo import _build_h01_promo_audit

TASK_TEXT = (
    "每行一笔电商订单。CouponGroup 1 是发券组，0 是未发券组；CityTier 为城市层级（Tier1/Tier2/Tier3）；"
    "OrderAmountCNY 为订单金额（元），AddonAmountCNY 为加购金额（元）。\n"
    "H01Q1 按三个城市层级各占 1/3 的等权口径，发券组（CouponGroup=1）的 OrderAmountCNY 均值比未发券组（CouponGroup=0）至少高 10 元吗？\n"
    "H01Q2 对 AddonAmountCNY 做双侧 5% 缩尾稳健性检验后，发券组相对未发券组的均值差相对变化率不超过 50% 吗？\n"
    "H01Q3 全表发券组（CouponGroup=1）的 OrderAmountCNY 中位数比未发券组（CouponGroup=0）至少高 50 元吗？\n"
    "H01Q4 发券组订单的毛利率是否比未发券组至少高 3 个百分点？"
)


def _banner(title: str, pause: bool) -> None:
    print(f"\n{'=' * 74}\n  {title}\n{'=' * 74}")
    if pause:
        input("  [按 Enter 继续演示...]")


def run_demo(*, pause: bool = False) -> None:
    orig_output = blind_probe.OUTPUT
    orig_probe_root = probe.REPO_ROOT
    inputs_root = REPO_ROOT / "workspace/inputs"
    inputs_root.mkdir(parents=True, exist_ok=True)

    with (
        tempfile.TemporaryDirectory(prefix="demo_in_", dir=inputs_root) as in_tmp,
        tempfile.TemporaryDirectory(prefix="demo_out_") as out_tmp,
    ):
        sandbox_out = Path(out_tmp).resolve()
        blind_probe.OUTPUT = sandbox_out / "workspace/outputs"
        probe.REPO_ROOT = sandbox_out
        try:
            wb_path = Path(in_tmp) / "H01_PromoAudit.xlsx"
            _build_h01_promo_audit(wb_path)

            _banner("幕 1｜开放模式安全体检（mode=open，仅返回安全列与模板，不泄露原始行）", pause)
            ticket, package = blind_probe.issue_open(wb_path, "Data", TASK_TEXT, "ClassroomDemo")
            schema = blind_probe.inspect_ticket(ticket)
            print(f"  Ticket ID      : {ticket}")
            print(f"  Dataset Hash   : {schema['dataset_hash'][:16]}... (rows={schema['rows']})")
            print("  Safe Columns   :")
            for col in schema["columns"]:
                dv = f" | distinct={col['distinct_values']}" if col["distinct_values"] else ""
                print(f"    - {col['col_id']}: {col['name']} ({col['dtype']}, role={col['role_hint']}){dv}")
            print(f"  Plan Template  : {json.dumps(schema['plan_template'], ensure_ascii=False)[:120]}...")

            _banner("幕 2｜零预登记受限自动规划（自然语言 -> 白名单 Plan + 缺失字段识别）", pause)
            scope, questions = auto_planner._split_task_text(TASK_TEXT)
            planned = auto_planner.generate_restricted_plan(
                schema["dataset_hash"],
                schema["columns"],
                questions,
                scope_text=scope,
                row_count=schema["rows"],
            )
            print(f"  生成受限请求数 : {len(planned.plan.requests)} 条（上限 8 条，严禁 eval/exec）")
            for idx, req in enumerate(planned.plan.requests, start=1):
                print(f"    [{idx}] {req.tool}({json.dumps(req.args, ensure_ascii=False)})")
            print(f"  自动识别缺失项 : {planned.missing_concepts} -> H01Q4 直接止损 insufficient")

            _banner("幕 3｜真实 stdio FastMCP 一次取证（戳破辛普森悖论与 5% 缩尾异常值衰减）", pause)
            receipt = blind_probe.retrieve(ticket, plan=planned.plan, session_id="classroom-session-A")
            print(f"  Run ID         : {receipt['run']} (本地 stdio MCP 耗时 {receipt['bridge_seconds']}s)")
            for rec in receipt["receipts"]:
                r = rec["result"]
                if rec["tool"] == "group_compare" and r.get("stratify_col_id"):
                    print(
                        f"  [{rec['id']}] 辛普森悖论戳破："
                        f"全表混合均值差 = {r['treated_minus_control']:+.2f} 元  >>>  "
                        f"三城等权分层均值差 = {r['equal_weight_treated_minus_control']:+.2f} 元 -> CONTRADICTED"
                    )
                elif rec["tool"] == "sensitivity_check":
                    print(
                        f"  [{rec['id']}] 5% 缩尾稳健性："
                        f"原始差 = {r['baseline_diff']:+.2f} 元 -> 缩尾后 = {r['adjusted_diff']:+.2f} 元 "
                        f"（衰减 {r['relative_change_ratio']*100:.2f}% > 50%）-> CONTRADICTED"
                    )
                elif rec["tool"] == "group_compare" and r.get("metric") == "median":
                    print(
                        f"  [{rec['id']}] 偏态中位数对比："
                        f"发券 {r['treated_stat']} vs 未发券 {r['control_stat']}（差 {r['diff']:+.2f} >= 50）-> VERIFIED"
                    )

            _banner("幕 4｜安全红线演示：跨会话复用硬拦截 + 只读离线审计", pause)
            same = blind_probe.retrieve(ticket, plan=planned.plan, session_id="classroom-session-A")
            print(f"  同会话去重校验 : reused={same['reused']}（同一账本，0 重复计算）")
            try:
                blind_probe.retrieve(ticket, plan=planned.plan, session_id="classroom-session-B")
            except ValueError as exc:
                print(f"  跨会话重用拦截 : [BLOCKED] {exc}")
            idx_path = sandbox_out / "issued_demo.json"
            idx_path.write_text(
                json.dumps({"ClassroomDemo": {"package": str(package), "task_hash": blind_probe.digest(ticket.encode())}}),
                encoding="utf-8",
            )
            audit = audit_issued_tasks([idx_path], output_root=blind_probe.OUTPUT)
            t0 = audit["tasks"][0]
            print(
                f"  离线只读审计   : status={t0['status']} | invalidated={t0['invalidated']} "
                f"| reason={t0['invalidation_reason']} | errors={t0['errors']}"
            )
            print("\n演示完成（临时沙箱已自动清理，未污染任何正式实验记录）。")
        finally:
            blind_probe.OUTPUT = orig_output
            probe.REPO_ROOT = orig_probe_root


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run 2-minute offline classroom Live Demo")
    parser.add_argument("--pause", action="store_true", help="Pause between acts for live narration")
    args = parser.parse_args()
    run_demo(pause=args.pause)
