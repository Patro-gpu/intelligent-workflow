"""Deterministic restricted statistical plan generator for arbitrary Excel workbooks.

Translates safe schema metadata (DatasetProfile + bounded distinct values) and natural-language
business questions into a whitelisted `workflows.probe.Plan` without organizer pre-registration,
question-ID mappings, reference answers, or arbitrary code execution.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
from typing import Any

from core.schema import StrictModel, canonical_json
from skills.skill_1_data_profiler.skill import build_default_registry
from workflows import blind_probe, probe

_CAMEL_RE = re.compile(r"[A-Z]+(?=[A-Z][a-z]|\b)|[A-Z]?[a-z]+|[0-9]+|[\u4e00-\u9fff]+")
_CN_DATE_RE = re.compile(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")

# Generic bilingual concept families for schema-driven column matching (never dataset/question IDs).
_CONCEPT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "amount": ("amount", "revenue", "sales", "value", "total", "net", "gbp", "usd", "cny", "金额", "净额", "销售额", "营收", "收入", "采购金额", "总额"),
    "hours": ("hours", "hour", "duration", "time", "absence", "时数", "小时", "时长", "缺勤"),
    "comments": ("comments", "comment", "reply", "replies", "评论", "评论数"),
    "reactions": ("reactions", "reaction", "likes", "like", "点赞", "互动"),
    "shares": ("shares", "share", "repost", "分享", "转发"),
    "price": ("price", "unitprice", "单价", "价格"),
    "quantity": ("quantity", "qty", "units", "数量", "件数"),
    "orders": ("orders", "order", "订单", "订单量"),
    "region": ("region", "area", "zone", "city", "country", "地区", "区域", "城市"),
    "channel": ("channel", "store", "source", "渠道", "门店"),
    "date": ("date", "day", "month", "year", "日期", "日", "月"),
    "weekday": ("weekday", "dayofweek", "星期", "周几", "工作日"),
    "cancel": ("credit", "cancel", "cancelled", "canceled", "return", "refund", "取消", "贷项", "冲销", "退货"),
    "status_type": ("status", "type", "category", "tier", "plan", "segment", "group", "类型", "类别", "分组", "档位"),
    "margin": ("margin", "profit", "gross", "cost", "毛利", "毛利率", "利润", "成本"),
    "gmv": ("gmv", "turnover", "order_value", "成交订单金额", "成交金额", "交易额"),
    "payment": ("payment", "paid", "settlement", "settled", "bank", "payout", "支付", "付款", "到账", "结算"),
    "entity_id": ("employee", "staff", "worker", "person", "member", "customer", "user", "client", "uid", "id", "员工", "人员", "客户", "用户", "工号", "编号"),
    "rate": ("rate", "ratio", "conversion", "churn", "defect", "率", "比率", "转化率", "流失率", "不良率"),
}

# Target concepts that cannot be computed if no column in the workbook belongs to the required family.
_REQUIRED_CONCEPT_RULES: tuple[tuple[str, re.Pattern[str], tuple[str, ...]], ...] = (
    (
        "margin_or_profit_field",
        re.compile(r"(毛利|毛利率|净利润|利润率|gross\s*margin|profit\s*margin|\bmargin\b|\bprofit\b)", re.I),
        ("margin",),
    ),
    (
        "gmv_or_order_amount_field",
        re.compile(r"(成交订单金额|成交金额|交易额|\bGMV\b)", re.I),
        ("gmv", "amount"),
    ),
    (
        "payment_or_settlement_record",
        re.compile(r"(实际支付|支付给客户|退款.*到账|是否到账|结算流水|付款记录|支付流水|actually\s+paid|settlement\s+status)", re.I),
        ("payment",),
    ),
    (
        "unique_entity_identifier",
        re.compile(r"(不同员工|员工数|多少名员工|独立员工|不同客户|独立客户|独立用户|distinct\s+employees|unique\s+users|unique\s+customers)", re.I),
        ("entity_id",),
    ),
)

_SENSITIVITY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("winsorize_5pct", re.compile(r"(缩尾|winsoriz)", re.I)),
    ("trim_top_1pct", re.compile(r"(去顶|截断|trim_top|top\s*1%)", re.I)),
    ("drop_outliers_iqr", re.compile(r"(\bIQR\b|四分位.*异常)", re.I)),
    ("median_vs_mean", re.compile(r"(median_vs_mean|中位数.*均值.*稳健)", re.I)),
    ("winsorize_5pct", re.compile(r"(异常值|极值|稳健性|敏感性|outlier|robust)", re.I)),
)

_STRATIFY_RE = re.compile(r"(分层|等权|各地区|各区域|分地区|分区域|各城市|各组|按.{1,8}分层|stratif)", re.I)
_MEDIAN_RE = re.compile(r"(中位数|\bmedian\b)", re.I)
_SUM_RE = re.compile(r"(合计|总和|总额|净额|总计|占比|总金额|总营收|\bsum\b|\btotal\b|\bnet\b)", re.I)
_MEAN_RE = re.compile(r"(均值|平均|倍率|至少是.{0,12}倍|\bmean\b|\baverage\b|\bavg\b)", re.I)
_COUNT_RE = re.compile(r"(记录数|条数|行数|笔数|\bcount\b)", re.I)
_RATE_RE = re.compile(r"(转化率|流失率|不良率|通过率|发生率|\brate\b)", re.I)


class QuestionPlanTrace(StrictModel):
    question: str
    status: str
    target_col_id: str | None = None
    group_col_id: str | None = None
    stratify_col_id: str | None = None
    metric: str | None = None
    missing_concepts: list[str] = []
    requests: list[probe.Probe] = []


class AutoPlanResult(StrictModel):
    plan: probe.Plan
    question_traces: list[QuestionPlanTrace]
    missing_concepts: list[str]


def _tokenize(text: str) -> set[str]:
    tokens = {m.group(0).lower() for m in _CAMEL_RE.finditer(text)}
    lowered = text.lower()
    tokens.add(lowered.strip())
    return {t for t in tokens if t}


def _column_concepts(col_name: str, role_hint: str) -> set[str]:
    tokens = _tokenize(col_name)
    lowered = col_name.lower()
    concepts: set[str] = set()
    for family, words in _CONCEPT_SYNONYMS.items():
        for w in words:
            if w in tokens or (len(w) >= 3 and w in lowered):
                concepts.add(family)
                break
    if role_hint == "id":
        concepts.add("entity_id")
    return concepts


def _extract_value_aliases(scope_text: str, columns: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """Parse generic code->label declarations from scope text, e.g. 'Channel 1 是 Horeca，2 是零售'."""
    aliases: dict[str, dict[str, list[str]]] = {}
    if not scope_text:
        return aliases
    col_by_lower = {c["name"].lower(): c for c in columns}

    # Split into sentences to keep alias bindings local to the sentence mentioning a column.
    for sentence in re.split(r"[。.\n;；]+", scope_text):
        sent = sentence.strip()
        if not sent:
            continue
        mentioned_cols = [c for cname, c in col_by_lower.items() if cname in sent.lower()]
        if len(mentioned_cols) != 1:
            continue
        col = mentioned_cols[0]
        distinct = col.get("distinct_values") or []
        if not distinct:
            continue
        distinct_strs = {str(v): v for v in distinct}
        col_id = col["col_id"]

        # Pattern 1: "<val> 是/为/表示/代表 <label>" or "=<val> 表示 <label>"
        for m in re.finditer(r"(?:^|[\s，,、=])([A-Za-z0-9_-]{1,20})\s*(?:是|为|表示|代表)\s*([^\s，,、。;；()（）]{1,20})", sent):
            raw_val, label = m.group(1), m.group(2)
            if raw_val in distinct_strs:
                aliases.setdefault(col_id, {}).setdefault(raw_val, []).append(label.lower())
        # Pattern 2: "<label> 为/是/= <val>"
        for m in re.finditer(r"([^\s，,、。;；()（）]{1,16})\s*(?:为|是|=)\s*([A-Za-z0-9_-]{1,20})(?:$|[\s，,、])", sent):
            label, raw_val = m.group(1), m.group(2)
            if raw_val in distinct_strs and label.lower() != col["name"].lower():
                aliases.setdefault(col_id, {}).setdefault(raw_val, []).append(label.lower())

        # Special generic phrase: "CreditInvoice=1 表示..." -> associate "取消标记"/"非取消标记" if present
        if "1" in distinct_strs and "0" in distinct_strs:
            if re.search(r"(取消|贷项|cancel|credit)", sent, re.I):
                aliases.setdefault(col_id, {}).setdefault("1", []).extend(["取消标记", "取消"])
                aliases.setdefault(col_id, {}).setdefault("0", []).extend(["非取消标记", "非取消"])
    return aliases


def _split_task_text(task_text: str) -> tuple[str, list[str]]:
    """Split a generic task text into scope context lines and individual question lines."""
    lines = [l.strip() for l in task_text.splitlines() if l.strip()]
    scope_lines: list[str] = []
    questions: list[str] = []
    q_prefix = re.compile(r"^(?:[A-Z]\d+Q\d+|Q\d+|\d+[.)、])\s+")
    for line in lines:
        if line.startswith(("task_id=", "mode=")):
            continue
        if q_prefix.match(line) or "？" in line or "?" in line:
            questions.append(line)
        else:
            scope_lines.append(line)
    if not questions and scope_lines:
        questions = [scope_lines[-1]]
    return "\n".join(scope_lines), questions


def _match_distinct_levels(question: str, col: dict[str, Any], col_aliases: dict[str, list[str]]) -> list[Any]:
    """Return distinct values of `col` explicitly matched in `question`."""
    distinct = col.get("distinct_values") or []
    if not distinct:
        return []
    q_lower = question.lower()
    matched: list[Any] = []

    # Date matching (e.g., "12 月 1 日" -> "2010-12-01")
    cn_dates = {(int(m.group(1)), int(m.group(2))) for m in _CN_DATE_RE.finditer(question)}
    iso_dates = {m.group(0) for m in _ISO_DATE_RE.finditer(question)}

    for val in distinct:
        sval = str(val)
        sval_lower = sval.lower()
        hit = False
        if len(sval_lower) >= 2 and sval_lower in q_lower:
            hit = True
        elif sval in iso_dates:
            hit = True
        elif cn_dates and re.fullmatch(r"\d{4}-\d{2}-\d{2}", sval):
            month, day = int(sval[5:7]), int(sval[8:10])
            if (month, day) in cn_dates:
                hit = True
        if not hit:
            for alias in col_aliases.get(sval, ()):
                if alias and alias in q_lower:
                    hit = True
                    break
        if hit:
            matched.append(val)
    return matched


def _score_numeric_column(question: str, col: dict[str, Any]) -> int:
    q_lower = question.lower()
    q_tokens = _tokenize(question)
    cname = col["name"]
    cname_lower = cname.lower()
    score = 0
    if len(cname_lower) >= 2 and cname_lower in q_lower:
        score += 10
    col_tokens = _tokenize(cname)
    score += 3 * len(col_tokens & q_tokens)
    col_concepts = _column_concepts(cname, col["role_hint"])
    for family in col_concepts:
        for syn in _CONCEPT_SYNONYMS.get(family, ()):
            if syn in q_lower:
                score += 4
                break
    return score


def _score_group_column(question: str, col: dict[str, Any], col_aliases: dict[str, list[str]]) -> tuple[int, list[Any]]:
    q_lower = question.lower()
    cname = col["name"]
    cname_lower = cname.lower()
    matched_levels = _match_distinct_levels(question, col, col_aliases)
    score = 0
    if len(cname_lower) >= 2 and cname_lower in q_lower:
        score += 8
    if matched_levels:
        score += 6 * len(matched_levels)
    col_concepts = _column_concepts(cname, col["role_hint"])
    for family in col_concepts:
        for syn in _CONCEPT_SYNONYMS.get(family, ()):
            if syn in q_lower:
                score += 3
                break
    # Also match generic Chinese/English bilingual nouns for common categorical values
    distinct = col.get("distinct_values") or []
    distinct_lower = {str(v).lower() for v in distinct}
    if distinct_lower == {"photo", "video"} and ("视频" in question or "照片" in question):
        score += 10
        matched_levels = list(distinct)
    return score, matched_levels


_CATEGORICAL_CONCEPTS = frozenset({"region", "channel", "date", "weekday", "cancel", "status_type"})
_CODE_NAME_RE = re.compile(r"(code|type|flag|tier|group|class|cat|level|channel|region|weekday|month|status|plan|segment|kind)", re.I)


def _is_group_candidate(col: dict[str, Any], aliases: dict[str, dict[str, list[str]]], row_count: int | None) -> bool:
    nunique = int(col["nunique"])
    if not (2 <= nunique <= 12) or col.get("distinct_values") is None:
        return False
    if col["role_hint"] == "group":
        return True
    if col["col_id"] in aliases:
        return True
    dtype = str(col["dtype"]).lower()
    if "float" in dtype:
        return False
    if "int" not in dtype:
        return True
    # Integer column with role_hint="numeric_metric": only treat as categorical group if
    # it looks like a discrete code/category rather than a continuous measurement.
    if row_count is not None and nunique >= row_count:
        return False
    concepts = _column_concepts(col["name"], col["role_hint"])
    if concepts & _CATEGORICAL_CONCEPTS or _CODE_NAME_RE.search(col["name"]):
        return True
    vals = col.get("distinct_values") or []
    if vals and all(isinstance(v, int) and 0 <= v <= 12 for v in vals) and nunique <= 6:
        return True
    return False


def generate_restricted_plan(
    dataset_hash: str,
    columns: list[dict[str, Any]],
    questions: list[str],
    *,
    scope_text: str = "",
    row_count: int | None = None,
    max_requests: int = 8,
) -> AutoPlanResult:
    """Deterministically build a restricted `probe.Plan` from schema summary and questions."""
    aliases = _extract_value_aliases(scope_text, columns)
    all_col_concepts: set[str] = set()
    for col in columns:
        all_col_concepts.update(_column_concepts(col["name"], col["role_hint"]))

    group_candidates = [c for c in columns if _is_group_candidate(c, aliases, row_count)]
    group_ids = {c["col_id"] for c in group_candidates}
    numeric_cols = [
        c for c in columns
        if (c["role_hint"] == "numeric_metric" and c["col_id"] not in group_ids)
        or (("int" in c["dtype"] or "float" in c["dtype"]) and c["col_id"] not in group_ids)
    ]

    all_requests: list[probe.Probe] = []
    seen_keys: set[str] = set()
    traces: list[QuestionPlanTrace] = []
    all_missing: list[str] = []
    primary_group_col: dict[str, Any] | None = None

    def add_request(req: probe.Probe, bucket: list[probe.Probe]) -> bool:
        key = canonical_json([req.tool, req.args])
        if key in seen_keys:
            bucket.append(req)
            return True
        if len(all_requests) >= max_requests:
            return False
        seen_keys.add(key)
        all_requests.append(req)
        bucket.append(req)
        return True

    for q in questions:
        # 1. Check for required target concepts that are completely absent from the workbook schema.
        missing: list[str] = []
        for concept_name, pattern, required_families in _REQUIRED_CONCEPT_RULES:
            if pattern.search(q) and not any(fam in all_col_concepts for fam in required_families):
                missing.append(concept_name)
        if missing:
            all_missing.extend(m for m in missing if m not in all_missing)
            traces.append(QuestionPlanTrace(
                question=q,
                status="missing_concept_gap",
                missing_concepts=missing,
            ))
            continue

        # 2. Detect sensitivity check request.
        sensitivity_method = None
        for method, pat in _SENSITIVITY_PATTERNS:
            if pat.search(q):
                sensitivity_method = method
                break

        # 3. Detect metric.
        if _MEDIAN_RE.search(q):
            metric = "median"
        elif _SUM_RE.search(q):
            metric = "sum"
        elif _COUNT_RE.search(q) and not _MEAN_RE.search(q):
            metric = "count"
        elif _RATE_RE.search(q) and not _MEAN_RE.search(q):
            metric = "rate"
        else:
            metric = "mean"

        # 4. Select group column (and optional stratify column).
        scored_groups = []
        for c in group_candidates:
            sc, lvls = _score_group_column(q, c, aliases.get(c["col_id"], {}))
            if sc > 0:
                scored_groups.append((sc, c["nunique"] == 2, c, lvls))
        scored_groups.sort(key=lambda item: (item[0], item[1]), reverse=True)

        group_col = scored_groups[0][2] if scored_groups else None
        matched_levels = scored_groups[0][3] if scored_groups else []

        # Fallback: inherit the task's primary binary group or pick a unique non-region binary group.
        if group_col is None:
            binary_groups = [c for c in group_candidates if c["nunique"] == 2]
            if primary_group_col is not None and primary_group_col["nunique"] == 2:
                group_col = primary_group_col
                matched_levels = list(group_col["distinct_values"])
            elif len(binary_groups) == 1:
                group_col = binary_groups[0]
                matched_levels = list(group_col["distinct_values"])
            elif len(binary_groups) > 1:
                non_region = [c for c in binary_groups if "region" not in _column_concepts(c["name"], c["role_hint"])]
                if len(non_region) == 1:
                    group_col = non_region[0]
                    matched_levels = list(group_col["distinct_values"])

        if group_col is not None and primary_group_col is None:
            primary_group_col = group_col

        stratify_col = None
        if _STRATIFY_RE.search(q):
            for _, _, cand, _ in scored_groups[1:]:
                if group_col is None or cand["col_id"] != group_col["col_id"]:
                    stratify_col = cand
                    break
            if stratify_col is None:
                other_groups = [
                    c for c in group_candidates
                    if group_col is None or c["col_id"] != group_col["col_id"]
                ]
                if len(other_groups) == 1:
                    stratify_col = other_groups[0]

        # 5. Select numeric target column (excluding chosen group/stratify columns).
        excluded_ids = {c["col_id"] for c in (group_col, stratify_col) if c is not None}
        target_pool = [c for c in numeric_cols if c["col_id"] not in excluded_ids]
        scored_targets = sorted(
            ((_score_numeric_column(q, c), c) for c in target_pool),
            key=lambda item: item[0],
            reverse=True,
        )
        target_col = None
        if scored_targets and scored_targets[0][0] > 0:
            target_col = scored_targets[0][1]
        elif len(target_pool) == 1:
            target_col = target_pool[0]

        if target_col is None:
            traces.append(QuestionPlanTrace(
                question=q,
                status="unmapped_target",
                group_col_id=group_col["col_id"] if group_col else None,
                metric=metric,
            ))
            continue

        q_reqs: list[probe.Probe] = []
        if sensitivity_method and group_col is not None and group_col["nunique"] == 2:
            add_request(
                probe.Probe(
                    tool="sensitivity_check",
                    args={
                        "target_col_id": target_col["col_id"],
                        "group_col_id": group_col["col_id"],
                        "method": sensitivity_method,
                    },
                ),
                q_reqs,
            )
            add_request(
                probe.Probe(
                    tool="group_compare",
                    args={
                        "target_col_id": target_col["col_id"],
                        "group_col_id": group_col["col_id"],
                        "metric": "mean",
                    },
                ),
                q_reqs,
            )
        elif metric in ("mean", "median") and group_col is not None and group_col["nunique"] == 2:
            args: dict[str, Any] = {
                "target_col_id": target_col["col_id"],
                "group_col_id": group_col["col_id"],
                "metric": metric,
            }
            if stratify_col is not None:
                args["stratify_col_id"] = stratify_col["col_id"]
            add_request(probe.Probe(tool="group_compare", args=args), q_reqs)
        elif group_col is not None:
            levels = matched_levels if len(matched_levels) >= 1 else list(group_col.get("distinct_values") or [])
            if len(levels) == 1 and group_col["nunique"] == 2:
                levels = list(group_col["distinct_values"])
            for lvl in levels[:4]:
                add_request(
                    probe.Probe(
                        tool="aggregate",
                        args={
                            "target_col_id": target_col["col_id"],
                            "metric": metric,
                            "filters": {group_col["col_id"]: lvl},
                        },
                    ),
                    q_reqs,
                )
        else:
            add_request(
                probe.Probe(
                    tool="aggregate",
                    args={"target_col_id": target_col["col_id"], "metric": metric},
                ),
                q_reqs,
            )

        traces.append(QuestionPlanTrace(
            question=q,
            status="planned" if q_reqs else "budget_capped",
            target_col_id=target_col["col_id"],
            group_col_id=group_col["col_id"] if group_col else None,
            stratify_col_id=stratify_col["col_id"] if stratify_col else None,
            metric=metric,
            requests=q_reqs,
        ))

    if not all_requests:
        all_requests.append(probe.Probe(tool="inspect_data", args={}))

    plan = probe.Plan(dataset_hash=dataset_hash, requests=all_requests[:max_requests])
    return AutoPlanResult(plan=plan, question_traces=traces, missing_concepts=all_missing)


def plan_workbook_task(workbook: Path, sheet: str, task_text: str) -> AutoPlanResult:
    """Register an authorized Excel workbook and deterministically build a restricted Plan."""
    registry = build_default_registry()
    profile = registry.register_table(workbook, sheet_name=sheet)
    df = registry.get_dataframe(profile.dataset_id)
    schema_summary = blind_probe.build_safe_schema_summary(profile, df)
    scope_text, questions = _split_task_text(task_text)
    return generate_restricted_plan(
        profile.dataset_hash,
        schema_summary,
        questions,
        scope_text=scope_text,
        row_count=profile.row_count,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate a restricted MCP Plan for an Excel workbook and task")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--sheet", required=True)
    parser.add_argument("--task-file", type=Path, required=True)
    args = parser.parse_args(argv)
    task_text = args.task_file.read_text(encoding="utf-8")
    result = plan_workbook_task(args.data, args.sheet, task_text)
    print(canonical_json(result.model_dump(mode="json")))


if __name__ == "__main__":
    main()
