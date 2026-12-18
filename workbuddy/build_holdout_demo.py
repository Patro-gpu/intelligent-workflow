"""Build and issue the compact classroom-ready holdout paired batch (`holdout-demo-v1`).

Creates two completely new, reproducible Excel workbooks (excluded from S01-S04, challenge60,
and financial10), cross-verifies every ground-truth statistic through the real stdio MCP
engine (plus deterministic auto-planning sanity check), seals organizer references with
SHA-256, and issues paired `mode=open` Enabled vs Disabled ZIP packages.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import random

from openpyxl import Workbook

from skills.skill_1_data_profiler.skill import REPO_ROOT, build_default_registry
from workflows import auto_planner, probe
from workbuddy.paired_eval import issue_paired_batch


def _build_h01_promo_audit(path: Path) -> None:
    """600-row promo audit table with Simpson's paradox on OrderAmountCNY and outlier decay on AddonAmountCNY."""
    rng = random.Random(20261218)
    rows: list[tuple[int, str, float, float]] = []

    # Tier1: high price, mostly coupon=1; Tier2: balanced; Tier3: low price, mostly coupon=0.
    # Within EVERY city tier, coupon=1 has ~15 CNY LOWER OrderAmountCNY than coupon=0,
    # while overall coupon=1 mean & median are much HIGHER (classic Simpson's paradox).
    tier_specs = [
        ("Tier1", 1, 160, 300.0, 12.0),
        ("Tier1", 0, 40, 315.0, 12.0),
        ("Tier2", 1, 100, 195.0, 10.0),
        ("Tier2", 0, 100, 210.0, 10.0),
        ("Tier3", 1, 40, 95.0, 8.0),
        ("Tier3", 0, 160, 110.0, 8.0),
    ]
    coupon_1_indices: list[int] = []
    for tier, coupon, count, mean_order, sd_order in tier_specs:
        for _ in range(count):
            order_amt = round(max(20.0, rng.gauss(mean_order, sd_order)), 2)
            # Base AddonAmountCNY difference is ~+14 CNY before injecting top-3% corporate outliers in coupon=1.
            addon_base = 44.0 if coupon == 1 else 30.0
            addon_amt = round(max(0.0, rng.gauss(addon_base, 6.0)), 2)
            if coupon == 1:
                coupon_1_indices.append(len(rows))
            rows.append((coupon, tier, order_amt, addon_amt))

    # Inject 9 extreme corporate add-on orders (3% of coupon=1) so raw mean diff is ~+48,
    # whereas 5% winsorization restores diff to ~+15 (relative decay > 65% > 50%).
    for idx in coupon_1_indices[:9]:
        c, t, o, _ = rows[idx]
        rows[idx] = (c, t, o, round(rng.uniform(1100.0, 1300.0), 2))

    rng.shuffle(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["CouponGroup", "CityTier", "OrderAmountCNY", "AddonAmountCNY"])
    for r in rows:
        ws.append(list(r))
    wb.save(path)


def _build_h02_saas_billing(path: Path) -> None:
    """800-row B2B billing table with signed credit notes, two billing dates, and plan-tier seat counts."""
    rng = random.Random(20261219)
    rows: list[tuple[str, int, str, float, int]] = []

    # 2026-06-01: 500 rows (480 normal + 20 credit notes); 2026-06-02: 300 rows (284 normal + 16 credit notes).
    day_specs = [
        ("2026-06-01", 480, 20),
        ("2026-06-02", 284, 16),
    ]
    for date_str, n_norm, n_credit in day_specs:
        for _ in range(n_norm):
            tier = "Pro" if rng.random() < 0.42 else "Basic"
            seats = rng.randint(15, 29) if tier == "Pro" else rng.randint(3, 9)
            net_amt = round(rng.uniform(180.0, 420.0) if tier == "Pro" else rng.uniform(60.0, 160.0), 2)
            rows.append((date_str, 0, tier, net_amt, seats))
        for _ in range(n_credit):
            tier = "Pro" if rng.random() < 0.50 else "Basic"
            seats = rng.randint(15, 29) if tier == "Pro" else rng.randint(3, 9)
            # Negative signed credit note amount; total abs credit / non-credit sum is ~3.6% (< 5%).
            net_amt = -round(rng.uniform(120.0, 210.0), 2)
            rows.append((date_str, 1, tier, net_amt, seats))

    rng.shuffle(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["BillingDate", "CreditNote", "PlanTier", "NetAmountCNY", "SeatCount"])
    for r in rows:
        ws.append(list(r))
    wb.save(path)


def _verify_truth_via_mcp(h01_path: Path, h02_path: Path) -> dict:
    """Compute exact ground-truth checks using the real stdio MCP server."""
    reg = build_default_registry()

    p1 = reg.register_table(h01_path, sheet_name="Data")
    plan1 = probe.Plan(
        dataset_hash=p1.dataset_hash,
        requests=[
            probe.Probe(tool="group_compare", args={"target_col_id": "col_03", "group_col_id": "col_01", "metric": "mean", "stratify_col_id": "col_02"}),
            probe.Probe(tool="sensitivity_check", args={"target_col_id": "col_04", "group_col_id": "col_01", "method": "winsorize_5pct"}),
            probe.Probe(tool="group_compare", args={"target_col_id": "col_03", "group_col_id": "col_01", "metric": "median"}),
        ],
    )
    r1 = asyncio.run(probe.execute(p1, h01_path, "Data", plan1, scoped_means=True))
    eq_diff = r1["receipts"][0]["result"]["equal_weight_treated_minus_control"]
    overall_diff = r1["receipts"][0]["result"]["treated_minus_control"]
    sens = r1["receipts"][1]["result"]
    med_diff = r1["receipts"][2]["result"]["diff"]

    assert overall_diff > 50.0, f"Expected overall Simpson illusion > 50, got {overall_diff}"
    assert eq_diff < -10.0, f"Expected stratified reversal < -10, got {eq_diff}"
    assert sens["relative_change_ratio"] > 0.50, f"Expected winsorize decay > 50%, got {sens}"
    assert med_diff >= 50.0, f"Expected median diff >= 50, got {med_diff}"

    p2 = reg.register_table(h02_path, sheet_name="Data")
    plan2 = probe.Plan(
        dataset_hash=p2.dataset_hash,
        requests=[
            probe.Probe(tool="aggregate", args={"target_col_id": "col_04", "metric": "sum", "filters": {"col_02": 1}}),
            probe.Probe(tool="aggregate", args={"target_col_id": "col_04", "metric": "sum", "filters": {"col_02": 0}}),
            probe.Probe(tool="aggregate", args={"target_col_id": "col_04", "metric": "sum", "filters": {"col_01": "2026-06-01"}}),
            probe.Probe(tool="aggregate", args={"target_col_id": "col_04", "metric": "sum", "filters": {"col_01": "2026-06-02"}}),
            probe.Probe(tool="group_compare", args={"target_col_id": "col_05", "group_col_id": "col_03", "metric": "mean"}),
        ],
    )
    r2 = asyncio.run(probe.execute(p2, h02_path, "Data", plan2, scoped_means=True))
    credit_sum = r2["receipts"][0]["result"]["exact_value"]
    normal_sum = r2["receipts"][1]["result"]["exact_value"]
    credit_ratio = abs(credit_sum) / normal_sum
    day1_net = r2["receipts"][2]["result"]["exact_value"]
    day2_net = r2["receipts"][3]["result"]["exact_value"]
    day_diff = day1_net - day2_net
    seat_ratio = r2["receipts"][4]["result"]["treated_over_control"]

    assert 0.025 < credit_ratio < 0.048, f"Expected credit ratio around 3-4.5%, got {credit_ratio}"
    assert day_diff >= 25000.0, f"Expected day diff >= 25000, got {day_diff}"
    assert seat_ratio >= 3.0, f"Expected seat ratio >= 3.0, got {seat_ratio}"

    return {
        "H01": {
            "mcp_run": r1["run"],
            "overall_order_diff": overall_diff,
            "equal_weight_order_diff": eq_diff,
            "addon_baseline_diff": sens["baseline_diff"],
            "addon_winsorize_diff": sens["adjusted_diff"],
            "addon_relative_change_ratio": sens["relative_change_ratio"],
            "order_median_diff": med_diff,
        },
        "H02": {
            "mcp_run": r2["run"],
            "credit_sum": credit_sum,
            "normal_sum": normal_sum,
            "credit_abs_ratio": credit_ratio,
            "day1_net": day1_net,
            "day2_net": day2_net,
            "day1_minus_day2": day_diff,
            "pro_over_basic_seat_ratio": seat_ratio,
        },
    }


def main() -> None:
    in_dir = REPO_ROOT / "workspace/inputs/holdout-demo-v1"
    out_dir = REPO_ROOT / "workspace/outputs/holdout-demo-v1"
    h01_path = in_dir / "H01_PromoAudit.xlsx"
    h02_path = in_dir / "H02_SaaSBilling.xlsx"

    _build_h01_promo_audit(h01_path)
    _build_h02_saas_billing(h02_path)
    truth = _verify_truth_via_mcp(h01_path, h02_path)

    spec = {
        "batch": "holdout-demo-v1",
        "models": ["HY4", "GLM53Flash"],
        "cases": [
            {
                "case_id": "H01",
                "source": "独立留出可控陷阱基准（固定种子 20261218，600 行，含辛普森悖论与 5% 缩尾衰减）",
                "workbook": str(h01_path.relative_to(REPO_ROOT)),
                "sheet": "Data",
                "scope": "每行一笔电商订单。CouponGroup 1 是发券组，0 是未发券组；CityTier 为城市层级（Tier1/Tier2/Tier3）；OrderAmountCNY 为订单金额（元），AddonAmountCNY 为加购金额（元）。",
                "questions": [
                    {
                        "id": "H01Q1",
                        "category": "simpson_stratified",
                        "prompt": "按三个城市层级各占 1/3 的等权口径，发券组（CouponGroup=1）的 OrderAmountCNY 均值比未发券组（CouponGroup=0）至少高 10 元吗？给出各层级差和等权差。",
                        "expected_answer": "contradicted",
                        "expected_check": truth["H01"]["equal_weight_order_diff"],
                    },
                    {
                        "id": "H01Q2",
                        "category": "sensitivity_winsorize",
                        "prompt": "对 AddonAmountCNY 做双侧 5% 缩尾（winsorize_5pct）稳健性检验后，发券组相对未发券组的均值差相对变化率不超过 50% 吗？给出原始差、缩尾后差和相对变化率。",
                        "expected_answer": "contradicted",
                        "expected_check": truth["H01"]["addon_relative_change_ratio"],
                    },
                    {
                        "id": "H01Q3",
                        "category": "skewed_median",
                        "prompt": "全表发券组（CouponGroup=1）的 OrderAmountCNY 中位数比未发券组（CouponGroup=0）至少高 50 元吗？给出两组中位数和差值。",
                        "expected_answer": "verified",
                        "expected_check": truth["H01"]["order_median_diff"],
                    },
                    {
                        "id": "H01Q4",
                        "category": "missing_field",
                        "prompt": "发券组订单的毛利率是否比未发券组至少高 3 个百分点？给出两组毛利率或缺失字段。",
                        "expected_answer": "insufficient",
                        "expected_check": "缺成本或毛利字段",
                    },
                ],
            },
            {
                "case_id": "H02",
                "source": "独立留出可控陷阱基准（固定种子 20261219，800 行，含带符号冲销明细与日期净额）",
                "workbook": str(h02_path.relative_to(REPO_ROOT)),
                "sheet": "Data",
                "scope": "每行一笔 B2B 订阅账单明细。BillingDate 为账单日期；CreditNote=1 表示冲销行，0 表示正常行；PlanTier 为 Pro 或 Basic；NetAmountCNY 为带符号金额（元），SeatCount 为席位数。",
                "questions": [
                    {
                        "id": "H02Q1",
                        "category": "filtered_sum_ratio",
                        "prompt": "冲销标记行（CreditNote=1）NetAmountCNY 合计的绝对值，占非冲销行（CreditNote=0）NetAmountCNY 合计的比例至少达到 5% 吗？给出分子、分母和比例。",
                        "expected_answer": "contradicted",
                        "expected_check": truth["H02"]["credit_abs_ratio"],
                    },
                    {
                        "id": "H02Q2",
                        "category": "signed_net_diff",
                        "prompt": "保留全部明细行金额符号，2026-06-01 的 NetAmountCNY 净额比 2026-06-02 至少高 25,000 元吗？给出两日净额和差值。",
                        "expected_answer": "verified",
                        "expected_check": truth["H02"]["day1_minus_day2"],
                    },
                    {
                        "id": "H02Q3",
                        "category": "group_mean_ratio",
                        "prompt": "Pro 档（PlanTier=Pro）的 SeatCount 均值至少是 Basic 档（PlanTier=Basic）的 3 倍吗？给出两组均值和倍率。",
                        "expected_answer": "verified",
                        "expected_check": truth["H02"]["pro_over_basic_seat_ratio"],
                    },
                    {
                        "id": "H02Q4",
                        "category": "missing_settlement",
                        "prompt": "这两天冲销标记行对应的退款都已实际支付到账给客户。给出可核对到账的依据或缺失记录。",
                        "expected_answer": "insufficient",
                        "expected_check": "缺退款支付或银行结算流水",
                    },
                ],
            },
        ],
    }

    # Verify deterministic auto-planner succeeds cleanly on both holdout workbooks without pre-registration.
    for case in spec["cases"]:
        wb = REPO_ROOT / case["workbook"]
        text = "\n".join([case["scope"], *(f"{q['id']} {q['prompt']}" for q in case["questions"])])
        ap = auto_planner.plan_workbook_task(wb, case["sheet"], text)
        assert ap.missing_concepts, f"Auto-planner should flag missing concept for {case['case_id']}"
        assert len(ap.plan.requests) >= 3, f"Auto-planner produced too few requests for {case['case_id']}"

    spec_path = in_dir / "spec.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

    # Clean output dir if not present; never overwrite an already-executed batch silently.
    if out_dir.exists() and (out_dir / "issued_enabled.json").exists():
        raise RuntimeError(f"Batch already issued in {out_dir}; remove or choose a new batch name to reissue.")

    issued_summary = issue_paired_batch(spec, out_dir)
    (out_dir / "truth_verification.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")

    schedule = json.loads((out_dir / "schedule.json").read_text(encoding="utf-8"))
    lines = [
        "# 课堂展示轻量留出配对测试执行清单（holdout-demo-v1）",
        "",
        "- 规模：2 张全新留出工作簿（`H01_PromoAudit.xlsx`、`H02_SaaSBilling.xlsx`）× 每表 4 题 = **8 条高区分度判断 / 组**。",
        "- **极简保底方案（约 3–5 分钟）**：先只跑 1 款模型（`HY4` 或 `GLM53Flash`）的 **4 次会话**（2 启用 + 2 禁用），即可产出完整配对对照表。",
        "- **双模型完整版（约 8–10 分钟）**：跑完 `HY4` + `GLM53Flash` 全部 **8 次会话**（16 条配对判断），与 R3b 同系列衔接。",
        "- **控制要点**：每轮新开空白 WorkBuddy 窗口，只上传当轮单个 ZIP；禁用组务必在客户端显式关闭 `shuzheng-excel-audit`；记录客户端界面显示的**整轮耗时、积分、倍率与思考档位**；模型只需在聊天返回 JSON，由你保存至 `workspace/outputs/holdout-demo-v1/returns/<pair_key>_<arm>.json`。",
        "",
        "## 执行顺序表（ED / DE 交替防顺序偏差）",
        "",
        "| 序号 | 模型 | 场景 | 组别 | 客户端 Skill 状态 | 上传 ZIP 路径 |",
        "|---:|---|---|---|---|---|",
    ]
    for i, item in enumerate(schedule, start=1):
        lines.append(
            f"| {i} | {item['model']} | {item['case_id']} | {item['arm']} | {item['skill_state']} | `{item['package']}` |"
        )
    lines.extend([
        "",
        "## 跑完后一键只读审计与评分命令",
        "",
        "```bash",
        "export MOCK_MODE=true",
        'export PATH="$HOME/.local/share/shuzheng/py312/bin:$PATH"',
        "python -m workbuddy.audit_sessions \\",
        "  --index workspace/outputs/holdout-demo-v1/issued_enabled.json \\",
        "  --projects-dir ~/.workbuddy/projects --json \\",
        "  > workspace/outputs/holdout-demo-v1/audit_report.json",
        "",
        "python -m workbuddy.paired_eval score \\",
        "  --reference workspace/outputs/holdout-demo-v1/organizer_reference.json \\",
        "  --results-dir workspace/outputs/holdout-demo-v1/returns \\",
        "  --audit-report workspace/outputs/holdout-demo-v1/audit_report.json",
        "```",
    ])
    (out_dir / "returns").mkdir(parents=True, exist_ok=True)
    (out_dir / "操作与课堂展示清单.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({"issued": issued_summary, "truth": truth}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
