"""Opt-in, receipt-only host interface. Each invocation owns a single stdio session."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import Field

from core.mcp_client import StatMCPClient, MCPToolError
from core.schema import EvidenceRecord, StrictModel, canonical_json
from core.security import sandbox_root
from skills.skill_1_data_profiler.skill import build_default_registry, REPO_ROOT


class Probe(StrictModel):
    tool: Literal["inspect_data", "aggregate", "group_compare", "sensitivity_check"]
    args: dict = Field(default_factory=dict, max_length=5)


class Plan(StrictModel):
    dataset_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    requests: list[Probe] = Field(min_length=1, max_length=8)


async def execute(profile, path, sheet, plan: Plan, *, scoped_means=False):
    if plan.dataset_hash != profile.dataset_hash:
        raise ValueError("Dataset changed")
    ids = {c.col_id for c in profile.columns}
    seen = set()
    requests = []
    for q in plan.requests:
        for k, v in q.args.items():
            if k in {"target_col_id", "factor_col_id", "group_col_id", "stratify_col_id"}:
                if not isinstance(v, str) or v not in ids:
                    raise ValueError("Unknown column")
            elif k not in {"metric", "method"} or not isinstance(v, str):
                raise ValueError("Unsupported argument")
        args = dict(q.args)
        if q.tool == "group_compare":
            args.setdefault("metric", "mean")
        if q.tool == "sensitivity_check":
            args.setdefault("method", "winsorize_5pct")
        key = canonical_json([q.tool, args])
        if key not in seen:
            seen.add(key)
            requests.append((q.tool, args))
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
            data = dict(ev.result)
            if "column_summaries" in data:
                data = {k: data[k] for k in ("row_count", "col_count", "duplicate_rows")}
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
