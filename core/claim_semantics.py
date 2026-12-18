"""Local claim binding. No model, tool dispatch or verdict authority."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
import operator
import re

from pydantic import Field, model_validator

from core.schema import ClaimSpec, DatasetProfile, StrictModel


class HostPlan(StrictModel):
    """A host can propose two registered columns, never supply answers or tools."""
    dataset_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    raw_text: str = Field(min_length=1, max_length=2000)
    base_col_id: str | None = Field(default=None, pattern=r"^col_[0-9]{2,3}$")
    current_col_id: str | None = Field(default=None, pattern=r"^col_[0-9]{2,3}$")
    group_col_id: str | None = Field(default=None, pattern=r"^col_[0-9]{2,3}$")
    target_col_id: str | None = Field(default=None, pattern=r"^col_[0-9]{2,3}$")

    @model_validator(mode="after")
    def one_pair(self):
        ids = [self.base_col_id, self.current_col_id, self.group_col_id, self.target_col_id]
        present = [k for k in ids if k is not None]
        if len(present) != 2 or present[0] == present[1] or bool(ids[0]) != bool(ids[1]):
            raise ValueError("Expected one pair of distinct columns")
        return self


_OPS = {
    "不低于": "ge", "不少于": "ge", "至少": "ge", ">=": "ge", "≥": "ge",
    "不高于": "le", "不超过": "le", "至多": "le", "<=": "le", "≤": "le",
    "高于": "gt", "超过": "gt", "大于": "gt", ">": "gt",
    "低于": "lt", "小于": "lt", "不足": "lt", "<": "lt",
    "等于": "eq", "=": "eq", "大约": "approx", "约为": "approx", "约": "approx",
}
_RATE = re.compile(r"([+-]?\d{1,12}(?:\.\d{1,10})?)\s*(个百分点|[%％])")
_PREFIX = re.compile(
    r"(?:本财年|本期|当期)?(?:商户)?(?:总)?(营收|营业收入|收入|转化率)"
    r"(?:较基期|同比)?(增长率|增长|下降|降低|减少|提升|提高|增加|上升|降幅|增幅)"
    r"(?:了|为)?(" + "|".join(_OPS) + r")?"
)


@dataclass(frozen=True)
class Comparison:
    op: str
    target: Decimal
    points: bool
    decline: bool

    def matches(self, change: Decimal) -> bool:
        value = -change if self.decline else change
        if self.op == "approx":
            return value.quantize(self.target, rounding=ROUND_HALF_UP) == self.target
        return getattr(operator, self.op)(value, self.target)


def comparison(text: str) -> Comparison | None:
    compact = re.sub(r"\s+", "", text).rstrip("。.")
    rate = _RATE.search(compact)
    if not rate or rate.end() != len(compact):
        return None
    prefix = _PREFIX.fullmatch(compact[:rate.start()])
    if not prefix:
        return None
    metric, verb, op = prefix.groups()
    points = rate[2] == "个百分点"
    if points != (metric == "转化率"):
        return None
    decline = verb in {"下降", "降低", "减少", "降幅"}
    target = Decimal(rate[1])
    if decline and target < 0:
        return None
    return Comparison(_OPS.get(op, "eq"), target, points, decline)


# Only pair columns with compatible units. Never fall back to positional order.
_REVENUE = (("base_revenue_wan", "current_revenue_wan"), ("base_revenue", "current_revenue"),
            ("基期营收", "本期营收"), ("上期营业收入", "本期营业收入"),
            ("上年营收", "当年营收"), ("上年同期营业收入", "本期营业收入"))
_RATES = (("base_conversion_rate_pct", "current_conversion_rate_pct"),
          ("基期转化率(%)", "本期转化率(%)"))


def period_pair(profile: DatasetProfile, points: bool, host: HostPlan | None = None):
    names = {}
    for col in profile.columns:
        name = col.sanitized_name.lower()
        if name in names:
            return None
        names[name] = col.col_id
    pairs = [(names[a], names[b]) for a, b in (_RATES if points else _REVENUE)
             if a in names and b in names]
    if host:
        selected = (host.base_col_id, host.current_col_id)
        if selected not in pairs:
            raise ValueError("Host column pair incompatible with metric or period")
        return selected
    return pairs[0] if len(pairs) == 1 else None


def bind_claim(claim: ClaimSpec, profile: DatasetProfile, registry, host: HostPlan | None):
    """Project a planning profile without changing the registered data or its identity."""
    if host and (host.dataset_hash != profile.dataset_hash or host.raw_text != claim.raw_text):
        raise ValueError("Host plan identity mismatch")
    if re.search(r"[%％]|百分点", claim.raw_text):
        if host and not host.base_col_id:
            raise ValueError("Host plan requires period columns")
        rule = comparison(claim.raw_text)
        if not rule or claim.scope_id != "global" or claim.time_window:
            return None
        pair = period_pair(profile, rule.points, host)
        if not pair or (rule.points and profile.row_count != 1):
            return None
        cols = {c.col_id: c for c in profile.columns}
        if any(cols[k].role_hint != "numeric_metric" for k in pair):
            return None
        selected = profile.model_copy(update={"columns": [cols[k] for k in pair],
                                             "candidate_group_cols": [], "col_count": 2})
        return claim, selected, dict(base=pair[0], current=pair[1], operator=rule.op,
                                     target=str(rule.target), points=rule.points, decline=rule.decline)

    # Bind explicit operands to the same orientation used by MCP's binary comparison.
    label = r"(非?工作日|[A-Za-z一-龥]{1,12}组)"
    match = re.fullmatch(label + r"的?(?:每小时)?平均(?:租车)?订单量?(高于|低于)" + label + r"[。.]?",
                         re.sub(r"\s+", "", claim.raw_text))
    if not match:
        if host:
            raise ValueError("Unsupported host claim")
        return None if "工作日" in claim.raw_text else (claim, profile, {})
    left, op, right = match.groups()
    if (left == right or claim.target_value is not None or claim.sub_claims
            or claim.scope_id != "global" or claim.time_window or claim.metric != "orders_mean_diff"):
        return None
    groups = [c for c in profile.columns if c.col_id in profile.candidate_group_cols]
    targets = [c for c in profile.columns if c.sanitized_name in {"orders", "订单量"}
               and c.role_hint == "numeric_metric"]
    if host:
        groups = [c for c in groups if c.col_id == host.group_col_id]
        targets = [c for c in targets if c.col_id == host.target_col_id]
        if not groups or not targets:
            raise ValueError("Host group or target mismatch")
    if len(groups) != 1 or len(targets) != 1:
        return None
    group, target = groups[0], targets[0]
    values = registry.get_dataframe(profile.dataset_id)[group.col_id]
    levels = set(values.dropna().unique())
    if values.isna().any():
        return None
    if levels == {left, right}:
        positive, source = max(left, right), "labels"
    elif levels == {0, 1}:
        conventions = {"workingday": ("工作日", "非工作日"), "是否工作日": ("工作日", "非工作日"),
                       "has_coupon": ("发券组", "未发券组"), "coupon_flag": ("发券组", "未发券组")}
        source = "header"
        if group.sanitized_name in conventions:
            positive, negative = conventions[group.sanitized_name]
            if {left, right} != {positive, negative}:
                return None
        elif group.sanitized_name == "group":
            source = "context"
            mapping = {f"group:1={a},0={b}": a for a, b in [(left, right), (right, left)]}
            mapping.update({f"group:0={a},1={b}": b for a, b in [(left, right), (right, left)]})
            positive = mapping.get(claim.context_notes)
            if not positive:
                return None
        else:
            return None
    else:
        return None
    increase = (left == positive) == (op == "高于")
    direction = "increase" if increase else "decrease"
    selected = profile.model_copy(update={"columns": [group, target], "col_count": 2,
                                          "candidate_group_cols": [group.col_id]})
    metric = f"{target.col_id}_mean_diff"
    return claim.model_copy(update={"direction": direction, "metric": metric}), selected, dict(
        group=group.col_id, target=target.col_id, left_is_treated=left == positive,
        source=source, direction=direction)
