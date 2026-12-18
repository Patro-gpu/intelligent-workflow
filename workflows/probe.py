"""Opt-in, receipt-only host interface. Each invocation owns a single stdio session."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field

from core.mcp_client import StatMCPClient, MCPToolError
from core.schema import EvidenceRecord, StrictModel, canonical_json
from core.security import sandbox_root
from skills.skill_1_data_profiler.skill import build_default_registry, REPO_ROOT

_COL_KEYS = frozenset({"target_col_id", "factor_col_id", "group_col_id", "stratify_col_id"})
_TOOL_ALLOWED_KEYS = {
    "inspect_data": frozenset({"target_col_id", "factor_col_id", "stratify_col_id"}),
    "aggregate": frozenset({"target_col_id", "metric", "filters"}),
    "group_compare": frozenset({"target_col_id", "group_col_id", "metric", "stratify_col_id"}),
    "sensitivity_check": frozenset({"target_col_id", "group_col_id", "method"}),
}
_AGG_METRICS = frozenset({"mean", "median", "sum", "count", "rate"})
_COMPARE_METRICS = frozenset({"mean", "median"})
_SENSITIVITY_METHODS = frozenset({"winsorize_5pct", "trim_top_1pct", "median_vs_mean", "drop_outliers_iqr"})


def _validate_filters(filters: object, valid_col_ids: set[str]) -> dict | None:
    if filters is None:
        return None
    if not isinstance(filters, dict) or len(filters) > 3:
        raise ValueError("Invalid filters")
    cleaned = {}
    for fk, fv in filters.items():
        if not isinstance(fk, str) or fk not in valid_col_ids:
            raise ValueError("Unknown filter column")
        if not isinstance(fv, (str, bool, int, float)):
            raise ValueError("Unsupported filter scalar")
        if isinstance(fv, float) and not math.isfinite(fv):
            raise ValueError("Non-finite filter value")
        if isinstance(fv, str) and len(fv) > 64:
            raise ValueError("Filter string too long")
        cleaned[fk] = fv
    return cleaned or None


def normalize_plan_requests(profile, plan: Plan) -> list[tuple[str, dict]]:
    """Validate a restricted Plan against profile columns/enums and deduplicate requests."""
    if plan.dataset_hash != profile.dataset_hash:
        raise ValueError("Dataset changed")
    ids = {c.col_id for c in profile.columns}
    seen = set()
    requests = []
    for q in plan.requests:
        allowed_keys = _TOOL_ALLOWED_KEYS[q.tool]
        args = {}
        for k, v in q.args.items():
            if k not in allowed_keys:
                raise ValueError("Unsupported argument")
            if k in _COL_KEYS:
                if v is None:
                    continue
                if not isinstance(v, str) or v not in ids:
                    raise ValueError("Unknown column")
                args[k] = v
            elif k == "filters":
                cleaned_filters = _validate_filters(v, ids)
                if cleaned_filters is not None:
                    args["filters"] = cleaned_filters
            elif k == "metric":
                valid_metrics = _AGG_METRICS if q.tool == "aggregate" else _COMPARE_METRICS
                if not isinstance(v, str) or v not in valid_metrics:
                    raise ValueError("Unsupported metric")
                args["metric"] = v
            elif k == "method":
                if not isinstance(v, str) or v not in _SENSITIVITY_METHODS:
                    raise ValueError("Unsupported sensitivity method")
                args["method"] = v
        if q.tool == "aggregate":
            if "target_col_id" not in args or "metric" not in args:
                raise ValueError("Aggregate requires target_col_id and metric")
        elif q.tool == "group_compare":
            if "target_col_id" not in args or "group_col_id" not in args:
                raise ValueError("Group compare requires target_col_id and group_col_id")
            args.setdefault("metric", "mean")
        elif q.tool == "sensitivity_check":
            if "target_col_id" not in args or "group_col_id" not in args:
                raise ValueError("Sensitivity check requires target_col_id and group_col_id")
            args.setdefault("method", "winsorize_5pct")
        key = canonical_json([q.tool, args])
        if key not in seen:
            seen.add(key)
            requests.append((q.tool, args))
    return requests


class Probe(StrictModel):
    tool: Literal["inspect_data", "aggregate", "group_compare", "sensitivity_check"]
    args: dict = Field(default_factory=dict, max_length=5)


class Plan(StrictModel):
    dataset_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    requests: list[Probe] = Field(min_length=1, max_length=8)


def project_receipt_result(result: dict) -> dict:
    """Project an EvidenceRecord result into the compact receipt view used by probe."""
    data = dict(result)
    if "column_summaries" in data:
        return {k: data[k] for k in ("row_count", "col_count", "duplicate_rows")}
    return data


async def execute(profile, path, sheet, plan: Plan, *, scoped_means=False):
    requests = normalize_plan_requests(profile, plan)
    run = "probe_" + uuid4().hex
    root = sandbox_root(REPO_ROOT / "workspace/outputs" / run)
    root.mkdir(parents=True, exist_ok=False)
    receipts = []
    options = (dict(allowed_roots=[Path(path).parent], output_root=root.parent, mean_details=True)
               if scoped_means else {})
    async with StatMCPClient(data_path=path, sheet_name=sheet, dataset_id=profile.dataset_id,
                             dataset_hash=profile.dataset_hash, run_id=run, **options) as client:
        await client.list_tools()
        for tool, args in requests:
            raw = await client.call_tool(tool, dict(args, dataset_id=profile.dataset_id, claim_id=run))
            ev = EvidenceRecord.model_validate(raw)
            if (ev.claim_id != run or ev.tool_id != tool or ev.execution_status != "ok"
                    or ev.result_hash != hashlib.sha256(canonical_json(ev.result).encode()).hexdigest()):
                raise MCPToolError("Invalid receipt")
            data = project_receipt_result(ev.result)
            receipts.append(dict(id=ev.evidence_id, tool=tool, args=args, applicable=ev.applicable,
                                 result=data, limitations=ev.limitations))
    output = dict(run=run, dataset_hash=profile.dataset_hash, receipts=receipts)
    with (root / "receipts.json").open("x", encoding="utf8") as f:
        json.dump(output, f, ensure_ascii=False, allow_nan=False)
    return output


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--data", required=True)
    parser.add_argument("--sheet", required=True)
    parser.add_argument("--plan", help="Inline JSON; omit for safe column IDs and snapshot hash")
    args = parser.parse_args()
    profile = build_default_registry().register_table(Path(args.data), sheet_name=args.sheet)
    if args.plan is None:
        result = dict(dataset_hash=profile.dataset_hash, rows=profile.row_count,
                      columns={c.col_id: c.dtype for c in profile.columns})
    else:
        if len(args.plan) > 8192:
            parser.error("Plan too large")
        try:
            result = asyncio.run(execute(profile, args.data, args.sheet, Plan.model_validate_json(args.plan)))
        except ValueError:
            parser.error("Plan or receipt rejected")
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
