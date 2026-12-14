r"""Skill 4: 确定性规则裁决与证据链核验报告（`skill_4_evidence_auditor`）。

职责（严格遵循三权分立——裁决权完全归确定性规则引擎，禁止模型覆盖硬规则）：
1. 灰色证据与稳健性相对变化率判定：$D = \frac{|\beta_1 - \beta_0|}{\max(|\beta_0|, \epsilon)}$（默认阈值 `0.20 / 0.50 / 0.05`）。
2. 确定性规则核验（`evaluate_evidence_rules`）与复合命题合取保护（防止方向通过被误判为因果 `verified`）。
3. 纯确定性最终裁决函数 `classify(state)`（`verified` | `limited` | `contradicted` | `insufficient`）。
4. 终裁模型输出机械校验 `validate_judge_output(raw_output, context)`（拦截不存在 `evidence_id`、`final_status` 越权与非法候选映射）。
5. 绑定 `evidence_id` 的可追溯 Markdown 审计报告生成（`render_markdown_report`）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from pydantic import ValidationError

from decimal import Decimal
from core.claim_semantics import comparison, period_pair
from core.schema import (
    AuditVerdict,
    BlindedJudgeInput,
    ClaimSpec,
    ClaimType,
    EvidenceRecord,
    DatasetProfile,
    FinalJudgeOutput,
    FinalJudgeOutputAdapter,
    IssueStatus,
    JudgeMappingCorrection,
    VerdictStatus,
    WorkflowState,
)

_FORBIDDEN_MAPPING_KEYS: Set[str] = {
    "final_status",
    "status",
    "override_rule",
    "override_hard_rule",
    "decisive_refutation",
}


def compute_relative_change_ratio(
    baseline: float,
    adjusted: float,
    eps: float = 1e-9,
) -> float:
    """计算稳健性相对变化率 D = |beta_1 - beta_0| / max(|beta_0|, eps)。"""
    return abs(adjusted - baseline) / max(abs(baseline), eps)


def assess_robustness(
    baseline: float,
    adjusted: float,
    *,
    warning_threshold: float = 0.20,
    severe_threshold: float = 0.50,
) -> Dict[str, Any]:
    """评估缩尾/去极值前后的稳健性变化等级。"""
    ratio = compute_relative_change_ratio(baseline, adjusted)
    sign_reversed = (baseline > 0 and adjusted < 0) or (baseline < 0 and adjusted > 0)
    if ratio > severe_threshold:
        severity = "severe"
    elif ratio > warning_threshold:
        severity = "warning"
    else:
        severity = "stable"
    return {
        "baseline": baseline,
        "adjusted": adjusted,
        "relative_change_ratio": round(ratio, 6),
        "severity": severity,
        "material_limitation": severity in ("warning", "severe"),
        "sign_reversed": sign_reversed,
    }


def _direction_matches(value: float, direction: Optional[str]) -> bool:
    if direction == "increase":
        return value > 0
    if direction == "decrease":
        return value < 0
    return True


def _admissible_records(state: WorkflowState) -> List[EvidenceRecord]:
    return [
        ev for eid, ev in state.evidence.items()
        if eid == ev.evidence_id and ev.claim_id == state.claim_id
        and ev.dataset_hash == state.dataset_hash and ev.execution_status == "ok" and ev.applicable
        and ev.tool_id in {"group_compare", "aggregate", "sensitivity_check", "inspect_data"}
    ]


def _period_change(profile: DatasetProfile, records: List[EvidenceRecord], points: bool):
    pair = period_pair(profile, points)
    if not pair or (points and profile.row_count != 1):
        return None
    if any(w.startswith(tuple(k + ":" for k in pair)) for w in profile.quality_warnings):
        return None
    sums = {}
    for ev in records:
        key = ev.result.get("target_col_id")
        if ev.tool_id != "aggregate" or ev.scope_id != "global" or key not in pair:
            continue
        if ev.result.get("metric") != "sum" or ev.result.get("value") is None:
            continue
        if key in sums or ev.sample_size != profile.row_count:
            return None
        sums[key] = Decimal(str(ev.result["value"]))
    if len(sums) != 2 or not all(x.is_finite() for x in sums.values()):
        return None
    base, current = (sums[k] for k in pair)
    if points:
        return current - base if 0 <= min(base, current) <= max(base, current) <= 100 else None
    return (current - base) * 100 / base if base > 0 else None


def _matches_group_estimand(claim: ClaimSpec, ev: EvidenceRecord, profile: DatasetProfile) -> bool:
    """Bind a model-selected comparison to the frozen column, statistic and treatment group."""
    data = ev.result
    cols = {c.col_id: c for c in profile.columns}
    target = cols.get(data.get("target_col_id"))
    group_id = data.get("group_col_id")
    if target is None or target.col_id == group_id or group_id not in profile.candidate_group_cols:
        return False
    metric = data.get("metric", "mean")
    metric_keys = {target.col_id, target.sanitized_name,
                   f"{target.sanitized_name}_{metric}_diff", f"{target.col_id}_{metric}_diff"}
    if claim.metric not in metric_keys or claim.scope_id != "global" or claim.time_window:
        return False
    preferred = [c.col_id for c in cols.values() if c.col_id in profile.candidate_group_cols
                 and c.sanitized_name in {"has_coupon", "coupon_flag", "treatment", "treated", "group"}]
    if (preferred or profile.candidate_group_cols) != [group_id]:
        return False
    if "stratify_col_id" in data:
        strat = data["stratify_col_id"]
        if strat in (group_id, target.col_id) or strat not in profile.candidate_group_cols:
            return False
    return True


def evaluate_evidence_rules(
    claim_spec: ClaimSpec,
    state: WorkflowState,
    *,
    warning_threshold: float = 0.20,
    severe_threshold: float = 0.50,
    significance_alpha: float = 0.05,
    profile: Optional[DatasetProfile] = None,
    magnitude_rel_tol: float = 0.15,
) -> WorkflowState:
    """基于账本中有效 `EvidenceRecord` 与 `IssueItem` 确定性更新 `WorkflowState` 布尔位。

    不直接修改输入对象，返回更新后的新 `WorkflowState` 副本。
    """
    next_state = state.model_copy(deep=True)
    if claim_spec.claim_id != state.claim_id:
        raise ValueError("Claim does not match workflow state")
    admissible = _admissible_records(next_state)
    next_state.decisive_refutation = False
    next_state.full_claim_supported = False
    next_state.core_supported = False
    next_state.material_limitation = False
    if len(admissible) != len(next_state.evidence):
        next_state.critical_gap = True

    # 检查是否存在不可补齐的关键数据/因果缺口
    has_unresolvable_gap = any(
        iss.status == IssueStatus.UNRESOLVABLE
        and iss.issue_type in ("missing_field", "causal_gap", "unidentifiable")
        for iss in next_state.issues.values()
    )
    if has_unresolvable_gap:
        next_state.critical_gap = True

    if not admissible:
        next_state.required_checks_complete = False
        return next_state

    core_supported = False
    magnitude_supported = True
    decisive_refutation = next_state.decisive_refutation
    material_limitation = next_state.material_limitation
    subgroup_coverage = False
    percent_growth = claim_spec.metric.endswith("growth_rate") or claim_spec.unit == "percent"
    rule = comparison(claim_spec.raw_text)
    percent_growth |= claim_spec.unit == "percentage_points" or rule is not None
    growth = None
    if percent_growth and profile:
        if (not rule or claim_spec.target_value != float(rule.target)
                or claim_spec.unit != ("percentage_points" if rule.points else "percent")
                or claim_spec.metric not in ({"conversion_rate_change"} if rule.points
                                             else {"growth_rate", "revenue_growth_rate"})):
            next_state.critical_gap = True
        else:
            growth = _period_change(profile, admissible, rule.points)
    known_columns = {c.col_id: c.sanitized_name for c in profile.columns} if profile else {}
    requires_strata = claim_spec.claim_type in (ClaimType.CAUSAL, ClaimType.UNIVERSAL)

    for ev in admissible:
        res = ev.result

        if profile and ev.tool_id in {"group_compare", "sensitivity_check"}:
            if percent_growth or not _matches_group_estimand(claim_spec, ev, profile):
                next_state.critical_gap = True
                continue

        # 1. 分组比较 / 分层混淆 / 子组反例检验
        if ev.tool_id == "group_compare":
            raw_diff = res.get("diff")
            p_value = res.get("p_value")
            strata = res.get("strata")

            if requires_strata and "stratify_col_id" in res and not strata:
                next_state.critical_gap = True
                continue
            if requires_strata and strata and isinstance(strata, list):
                strata_diffs = [
                    float(s["diff"])
                    for s in strata
                    if isinstance(s, dict) and s.get("diff") is not None
                ]
                subgroup_coverage = len(strata_diffs) == len(strata)
                if not subgroup_coverage:
                    next_state.critical_gap = True
                if strata_diffs:
                    # 全称命题存在可靠负向子组反例 -> 决定性反证
                    if claim_spec.claim_type == ClaimType.UNIVERSAL and any(
                        not _direction_matches(d, claim_spec.direction) for d in strata_diffs
                    ):
                        decisive_refutation = True

                    # 分层归零或反向针对因果/全称声明。总体方向另由 raw_diff 核验。
                    all_collapsed = all(abs(d) <= 1e-6 for d in strata_diffs)
                    all_reversed = all(
                        not _direction_matches(d, claim_spec.direction) for d in strata_diffs
                    )
                    if subgroup_coverage and (all_collapsed or all_reversed) and claim_spec.direction in ("increase", "decrease"):
                        decisive_refutation = True
            if raw_diff is None:
                next_state.critical_gap = True
            else:
                diff_val = float(raw_diff)
                dir_ok = _direction_matches(diff_val, claim_spec.direction)
                sig_ok = p_value is None or float(p_value) <= significance_alpha
                if claim_spec.direction not in ("increase", "decrease") and claim_spec.target_value is None:
                    continue
                if dir_ok and sig_ok:
                    core_supported = True
                elif not dir_ok:
                    decisive_refutation = True

                # 幅度断言误差核验
                if claim_spec.target_value is not None and claim_spec.claim_type in (
                    ClaimType.MAGNITUDE,
                    ClaimType.CAUSAL,
                ):
                    target = float(claim_spec.target_value)
                    rel_err = abs(diff_val - target) / max(abs(target), 1e-9)
                    if rel_err > magnitude_rel_tol:
                        magnitude_supported = False
                        decisive_refutation = True

        # 2. 聚合口径与分母增长率检验
        elif ev.tool_id == "aggregate":
            if ev.scope_id != claim_spec.scope_id or claim_spec.time_window:
                continue
            if percent_growth:
                observed = growth if profile else res.get("growth_rate_pct")
                if rule and observed is not None:
                    if rule.matches(Decimal(str(observed))):
                        core_supported = True
                    else:
                        decisive_refutation = True
                        magnitude_supported = False
                    continue
            elif claim_spec.claim_type in (ClaimType.DESCRIPTIVE, ClaimType.MAGNITUDE) and not claim_spec.metric.endswith("_diff"):
                col_id = res.get("target_col_id")
                if profile and claim_spec.metric not in {
                    f"{col_id}_{res.get('metric')}", f"{known_columns.get(col_id)}_{res.get('metric')}",
                }:
                    continue
                observed = res.get("value")
            else:
                continue
            if observed is not None and claim_spec.target_value is not None:
                obs_val = float(observed)
                target = float(claim_spec.target_value)
                rel_err = abs(obs_val - target) / max(abs(target), 1e-9)
                if rel_err <= magnitude_rel_tol:
                    core_supported = True
                else:
                    magnitude_supported = False
                    decisive_refutation = True
            elif observed is not None:
                core_supported = True

        # 3. 稳健性 / 异常值敏感性检验
        elif ev.tool_id == "sensitivity_check":
            baseline = res.get("baseline_diff")
            adjusted = res.get("adjusted_diff")
            if baseline is None or adjusted is None:
                next_state.critical_gap = True
            else:
                rob = assess_robustness(
                    float(baseline),
                    float(adjusted),
                    warning_threshold=warning_threshold,
                    severe_threshold=severe_threshold,
                )
                if rob["sign_reversed"]:
                    decisive_refutation = True
                elif rob["material_limitation"]:
                    material_limitation = True
                    # 方向命题在缩尾后方向仍成立 -> 核心方向支持但存在重大局限 (limited)
                    if _direction_matches(float(adjusted), claim_spec.direction):
                        core_supported = True
                    # 严格幅度断言在缩尾后严重衰减超过 50% -> 完整幅度不成立
                    if claim_spec.claim_type == ClaimType.MAGNITUDE and rob["severity"] == "severe":
                        magnitude_supported = False

    # 复合命题合取保护：因果命题若缺少因果识别/分层控制证据，不可将方向通过误判为整体 verified
    # Stratified association can refute a causal claim, but cannot establish identification.
    if claim_spec.claim_type == ClaimType.CAUSAL or (claim_spec.claim_type == ClaimType.UNIVERSAL and not subgroup_coverage):
        next_state.critical_gap = True

    next_state.required_checks_complete = not next_state.pending_tests and not next_state.critical_gap
    next_state.core_supported = core_supported
    next_state.decisive_refutation = decisive_refutation
    next_state.material_limitation = material_limitation
    next_state.full_claim_supported = (
        core_supported
        and magnitude_supported
        and not decisive_refutation
        and not material_limitation
        and not next_state.critical_gap
    )
    for sub in claim_spec.sub_claims:
        if not sub.required:
            continue
        if (sub.scope_id != claim_spec.scope_id or sub.metric != claim_spec.metric) and profile is None:
            # A standalone bundle without a column profile cannot re-bind parent receipts to a new estimand.
            next_state.critical_gap = True
            next_state.required_checks_complete = next_state.full_claim_supported = False
            continue
        sub_claim = claim_spec.model_copy(update={
            **sub.model_dump(exclude={"sub_claim_id", "required"}), "sub_claims": [],
        })
        evaluated = evaluate_evidence_rules(
            sub_claim, state, profile=profile, warning_threshold=warning_threshold,
            severe_threshold=severe_threshold, significance_alpha=significance_alpha,
            magnitude_rel_tol=magnitude_rel_tol,
        )
        sub_status = classify(evaluated)
        if sub_status == VerdictStatus.CONTRADICTED:
            next_state.decisive_refutation = True
        elif sub_status == VerdictStatus.INSUFFICIENT:
            next_state.critical_gap = True
            next_state.required_checks_complete = False
        elif sub_status == VerdictStatus.LIMITED:
            next_state.material_limitation = True
        next_state.full_claim_supported &= sub_status == VerdictStatus.VERIFIED
    return next_state


def classify(state: WorkflowState) -> VerdictStatus:
    """纯确定性最终裁决函数（严格按 V2 蓝图优先级）。

    优先级：
    1. 有效决定性反证 -> `contradicted`
    2. 关键缺口 / 未决冲突 / 必要检验未完 -> `insufficient`
    3. 完整支持且无重大局限 -> `verified`
    4. 核心支持但存在重大局限 -> `limited`
    5. 默认保守兜底 -> `insufficient`
    """
    if state.decisive_refutation:
        return VerdictStatus.CONTRADICTED
    if state.critical_gap or state.unresolved_conflict or not state.required_checks_complete:
        return VerdictStatus.INSUFFICIENT
    if state.full_claim_supported and not state.material_limitation:
        return VerdictStatus.VERIFIED
    if state.core_supported and state.material_limitation:
        return VerdictStatus.LIMITED
    return VerdictStatus.INSUFFICIENT


def check_invariants(state: WorkflowState) -> Tuple[bool, List[str]]:
    """检查 6 条全局强制不变量，返回 `(all_passed, violations)`。"""
    violations: List[str] = []
    if state.round > 2:
        violations.append(f"round={state.round} exceeds limit 2")
    if state.judge_calls > 1:
        violations.append(f"judge_calls={state.judge_calls} exceeds limit 1")
    if state.duplicate_tool_executions != 0:
        violations.append(f"duplicate_tool_executions={state.duplicate_tool_executions} != 0")
    if state.invalid_evidence_accepted != 0:
        violations.append(f"invalid_evidence_accepted={state.invalid_evidence_accepted} != 0")
    if state.judge_rule_overrides != 0:
        violations.append(f"judge_rule_overrides={state.judge_rule_overrides} != 0")
    if state.tool_calls_after_terminal != 0:
        violations.append(f"tool_calls_after_terminal={state.tool_calls_after_terminal} != 0")
    return len(violations) == 0, violations


def validate_judge_output(
    raw_output: Any,
    context: BlindedJudgeInput,
) -> Tuple[bool, Optional[FinalJudgeOutput], List[str]]:
    """机械核验终裁模型输出：拦截越权字段、不存在的 `evidence_id` 与非法候选 ID。"""
    reasons: List[str] = []

    if isinstance(raw_output, dict) and any(k in raw_output for k in _FORBIDDEN_MAPPING_KEYS):
        reasons.append("Judge output attempted forbidden rule/status override field")
        return False, None, reasons

    try:
        parsed: FinalJudgeOutput = FinalJudgeOutputAdapter.validate_python(raw_output)
    except ValidationError as exc:
        reasons.append(f"Schema validation failed: {exc.errors()[0]['msg']}")
        return False, None, reasons

    if parsed.claim_id != context.claim_id:
        reasons.append("claim_id mismatch")
    if parsed.issue_id != context.unresolved_issue_id:
        reasons.append("issue_id mismatch")

    admissible_ids: Set[str] = {
        ev.evidence_id
        for ev in context.admissible_evidence
        if ev.execution_status == "ok" and ev.applicable
    }
    valid_candidate_ids: Set[str] = {
        str(c.get("candidate_id") or c.get("id"))
        for c in context.candidate_interpretations
        if isinstance(c, dict) and (c.get("candidate_id") or c.get("id"))
    }

    if isinstance(parsed, JudgeMappingCorrection):
        if parsed.candidate_id not in valid_candidate_ids:
            reasons.append("Unknown candidate_id")
        if not parsed.evidence_ids:
            reasons.append("Mapping correction must cite at least one admissible evidence_id")
        unknown_ev = [eid for eid in parsed.evidence_ids if eid not in admissible_ids]
        if unknown_ev:
            reasons.append("Cited non-existent or inadmissible evidence_ids")
        # A mapping must match a single explicit candidate relation for *each* cited record.
        candidate = next((c for c in context.candidate_interpretations
                          if c.get("candidate_id") == parsed.candidate_id), {})
        relation = candidate.get("relation")
        if (relation not in ("supports", "limits", "contradicts")
                or candidate.get("rule_id") != parsed.rule_id or parsed.unresolved_issue_ids
                or set(parsed.proposed_mapping) != set(parsed.evidence_ids)
                or set(parsed.evidence_ids) != set(candidate.get("cited_evidence_ids", []))):
            reasons.append("Mapping is outside the frozen candidate or rule")
        claim = context.claim_spec
        for ev in context.admissible_evidence:
            if ev.evidence_id not in parsed.evidence_ids:
                continue
            single = WorkflowState(run_id="check", claim_id=claim.claim_id, dataset_hash=ev.dataset_hash,
                                   evidence={ev.evidence_id: ev})
            flags = evaluate_evidence_rules(claim, single)
            actual = ("contradicts" if flags.decisive_refutation else "limits" if flags.material_limitation
                      else "supports" if flags.core_supported else None)
            if actual is None or actual != relation or parsed.proposed_mapping.get(ev.evidence_id) != actual:
                reasons.append("Mapping cannot be verified from cited evidence")

    if reasons:
        return False, None, reasons
    return True, parsed, []


def build_audit_verdict(
    claim_spec: ClaimSpec,
    state: WorkflowState,
    *,
    revised_claim: Optional[str] = None,
) -> AuditVerdict:
    """汇总确定性裁决与有效证据 ID，输出冻结契约 `AuditVerdict`。"""
    status = classify(state)
    invariants_ok, violations = check_invariants(state)

    admissible_evs = _admissible_records(state)
    cited_ids = sorted(ev.evidence_id for ev in admissible_evs)

    key_findings: List[str] = []
    limitations: List[str] = []
    for ev in admissible_evs:
        key_findings.append(
            f"[{ev.evidence_id}] `{ev.tool_id}` ({ev.scope_id}, n={ev.sample_size}): {ev.result}"
        )
        for lim in ev.limitations:
            limitations.append(f"[{ev.evidence_id}] {lim}")

    if state.model_diversity_lost:
        limitations.append("双方主力模型同时降级为同一备用模型（model_diversity_lost=True），异构辩论多样性受损。")
    if state.critical_gap:
        limitations.append("存在未补齐的关键字段或因果识别缺口，拒绝越权外推结论。")
    if not invariants_ok:
        limitations.extend(f"不变量告警：{v}" for v in violations)

    return AuditVerdict(
        claim_id=claim_spec.claim_id,
        status=status,
        cited_evidence_ids=cited_ids,
        key_findings=key_findings,
        limitations=limitations,
        revised_claim=revised_claim,
        stop_reason=state.stop_reason or f"RULE_FINALIZE:{status.value}",
        invariants_passed=invariants_ok,
    )


def render_markdown_report(
    claim_spec: ClaimSpec,
    verdict: AuditVerdict,
    state: WorkflowState,
) -> str:
    """生成绑定 `evidence_id` 的确定性 Markdown 审计报告。"""
    invariants_ok, violations = check_invariants(state)
    lines: List[str] = [
        f"# 《数证 Audit》证据链核验报告 — `{claim_spec.claim_id}`",
        "",
        f"- **最终确定性裁决**：`{verdict.status.value.upper()}`",
        f"- **待审原始声明**：{claim_spec.raw_text}",
        f"- **命题类型**：`{claim_spec.claim_type.value}`（指标：`{claim_spec.metric}`）",
        f"- **终止原因**：`{verdict.stop_reason}`",
        f"- **6 条全局不变量**：{'全部通过' if invariants_ok else '存在违背：' + '; '.join(violations)}",
        "",
        "## 一、可追溯证据核验明细",
    ]
    if verdict.key_findings:
        for finding in verdict.key_findings:
            lines.append(f"- {finding}")
    else:
        lines.append("- （无有效可采纳证据记录）")

    lines.append("")
    lines.append("## 二、局限性与风险提示")
    if verdict.limitations:
        for lim in verdict.limitations:
            lines.append(f"- {lim}")
    else:
        lines.append("- 无显著统计局限或安全异常。")

    if verdict.revised_claim:
        lines.extend(["", "## 三、建议修正表述", f"> {verdict.revised_claim}"])

    lines.extend(
        [
            "",
            "## 四、运行不变量审计",
            "| 不变量 | 当前值 | 约束 |",
            "| :--- | :--- | :--- |",
            f"| `round` | {state.round} | `<= 2` |",
            f"| `judge_calls` | {state.judge_calls} | `<= 1` |",
            f"| `duplicate_tool_executions` | {state.duplicate_tool_executions} | `== 0` |",
            f"| `invalid_evidence_accepted` | {state.invalid_evidence_accepted} | `== 0` |",
            f"| `judge_rule_overrides` | {state.judge_rule_overrides} | `== 0` |",
            f"| `tool_calls_after_terminal` | {state.tool_calls_after_terminal} | `== 0` |",
            "",
        ]
    )
    return "\n".join(lines)


def load_audit_input(input_path: str | Path) -> Tuple[ClaimSpec, WorkflowState]:
    """加载 Skill 4 审计输入：同时兼容主工作流 `state_bundle.json` 与独立通用 JSON / CSV 证据清单。"""
    import csv
    import hashlib
    import json

    from core.schema import IssueItem

    path = Path(input_path)
    suffix = path.suffix.lower()

    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if not rows:
            raise ValueError(f"Standalone evidence CSV is empty: {path}")

        first = rows[0]
        claim_id = (first.get("claim_id") or "claim_standalone_csv").strip()
        raw_text = (first.get("claim_text") or first.get("raw_text") or "").strip()
        if not raw_text:
            raise ValueError("Standalone CSV must include non-empty 'claim_text' or 'raw_text'")
        claim_type_str = (first.get("claim_type") or "magnitude").strip()
        metric = (first.get("metric") or "target_metric").strip()
        direction = (first.get("direction") or "").strip() or None
        target_raw = (first.get("target_value") or "").strip()
        target_value = float(target_raw) if target_raw else None
        unit = (first.get("unit") or "").strip() or None

        claim_spec = ClaimSpec(
            claim_id=claim_id,
            raw_text=raw_text,
            claim_type=ClaimType(claim_type_str),
            metric=metric,
            direction=direction,
            target_value=target_value,
            unit=unit,
            scope_id=(first.get("scope_id") or "global").strip() or "global",
            context_notes=(first.get("context_notes") or "").strip(),
        )
        dataset_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        ev_map: Dict[str, EvidenceRecord] = {}
        for idx, row in enumerate(rows, start=1):
            ev_id = (row.get("evidence_id") or f"ev_csv_{idx:02d}").strip()
            res_raw = (row.get("result_json") or "{}").strip()
            result_dict = json.loads(res_raw) if res_raw else {}
            sample_raw = (row.get("sample_size") or "").strip()
            sample_size = int(float(sample_raw)) if sample_raw else None
            lim_raw = (row.get("limitations") or "").strip()
            limitations = [s.strip() for s in lim_raw.split(";") if s.strip()] if lim_raw else []
            ev_map[ev_id] = EvidenceRecord(
                evidence_id=ev_id,
                claim_id=claim_id,
                dataset_hash=dataset_hash,
                tool_id=(row.get("tool_id") or "group_compare").strip(),
                execution_status="ok",
                scope_id=(row.get("scope_id") or "global").strip() or "global",
                sample_size=sample_size,
                result=result_dict,
                applicable=True,
                limitations=limitations,
            )
        state = WorkflowState(
            run_id=f"standalone_{path.stem}",
            claim_id=claim_id,
            dataset_hash=dataset_hash,
            evidence=ev_map,
        )
        return claim_spec, state

    raw = json.loads(path.read_text(encoding="utf-8"))
    # 模式 1：100% 向后兼容主工作流完整状态包
    if "claim_spec" in raw and "workflow_state" in raw:
        return ClaimSpec.model_validate(raw["claim_spec"]), WorkflowState.model_validate(raw["workflow_state"])

    # 模式 2：独立通用轻量 JSON 指标核验证据清单
    claim_block = raw.get("claim")
    if isinstance(claim_block, dict):
        claim_spec = ClaimSpec.model_validate(
            {
                "claim_id": claim_block.get("claim_id", "claim_standalone"),
                "raw_text": claim_block.get("raw_text") or claim_block.get("text", ""),
                "claim_type": claim_block.get("claim_type", "magnitude"),
                "metric": claim_block.get("metric", "target_metric"),
                "direction": claim_block.get("direction"),
                "target_value": claim_block.get("target_value"),
                "unit": claim_block.get("unit"),
                "scope_id": claim_block.get("scope_id", "global"),
                "time_window": claim_block.get("time_window"),
                "context_notes": claim_block.get("context_notes", ""),
                "sub_claims": claim_block.get("sub_claims", []),
            }
        )
    elif "claim_text" in raw:
        claim_spec = ClaimSpec(
            claim_id=raw.get("claim_id", "claim_standalone"),
            raw_text=str(raw["claim_text"]),
            claim_type=ClaimType(raw.get("claim_type", "magnitude")),
            metric=str(raw.get("metric", "target_metric")),
            direction=raw.get("direction"),
            target_value=raw.get("target_value"),
            unit=raw.get("unit"),
            scope_id=str(raw.get("scope_id", "global")),
            context_notes=str(raw.get("context_notes", "")),
        )
    else:
        raise ValueError(
            "Unsupported input JSON format. Provide either {claim_spec, workflow_state} or standalone {claim, evidences}."
        )

    dataset_hash = str(raw.get("dataset_hash") or hashlib.sha256(path.read_bytes()).hexdigest())
    run_id = str(raw.get("run_id") or f"standalone_{path.stem}")

    ev_map = {}
    for idx, item in enumerate(raw.get("evidences", []), start=1):
        ev_id = str(item.get("evidence_id") or f"ev_standalone_{idx:02d}")
        ev_map[ev_id] = EvidenceRecord(
            evidence_id=ev_id,
            claim_id=claim_spec.claim_id,
            dataset_hash=str(item.get("dataset_hash") or dataset_hash),
            tool_id=str(item.get("tool_id", "group_compare")),
            tool_version=str(item.get("tool_version", "1.0")),
            execution_status=item.get("execution_status", "ok"),
            estimand=str(item.get("estimand", "")),
            scope_id=str(item.get("scope_id", "global")),
            sample_size=item.get("sample_size"),
            unit=item.get("unit"),
            result=dict(item.get("result", {})),
            applicable=bool(item.get("applicable", True)),
            assumption_checks=dict(item.get("assumption_checks", {})),
            limitations=list(item.get("limitations", [])),
        )

    issue_map = {}
    for idx, iss in enumerate(raw.get("issues", []), start=1):
        iss_id = str(iss.get("issue_id") or f"iss_standalone_{idx:02d}")
        issue_map[iss_id] = IssueItem(
            issue_id=iss_id,
            issue_type=str(iss.get("issue_type", "missing_field")),
            target_claim_id=claim_spec.claim_id,
            scope_id=str(iss.get("scope_id", "global")),
            rule_id=str(iss.get("rule_id", "R_STANDALONE")),
            status=IssueStatus(iss.get("status", "open")),
            rationale=str(iss.get("rationale", "")),
            evidence_ids=list(iss.get("evidence_ids", [])),
        )

    state = WorkflowState(
        run_id=run_id,
        claim_id=claim_spec.claim_id,
        dataset_hash=dataset_hash,
        evidence=ev_map,
        issues=issue_map,
    )
    return claim_spec, state


def export_docx_report(
    claim_spec: ClaimSpec,
    verdict: AuditVerdict,
    state: WorkflowState,
    output_path: str | Path,
) -> Path:
    """导出正式排版 Word（`.docx`）审计报告。"""
    from core.office_io import export_audit_docx

    return export_audit_docx(claim_spec, verdict, state, output_path)
