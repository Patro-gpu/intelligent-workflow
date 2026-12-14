"""Local on-demand stat skill. Only codes registered by the operator, never model paths."""
from __future__ import annotations

import argparse
import asyncio
import json

from core.security import sandbox_root
from skills.skill_1_data_profiler.skill import REPO_ROOT, build_default_registry
from workflows.probe import Plan, execute


def load_catalog():
    path = REPO_ROOT / "configs/desk.json"
    if not path.exists():
        path = REPO_ROOT / "workspace/outputs/challenge60/desk.json"
    return json.loads(sandbox_root(path).read_text(encoding="utf8"))


async def ask(codes, catalog):
    codes = list(dict.fromkeys(codes))
    if not 1 <= len(codes) <= 24 or not all(k in catalog for k in codes):
        raise ValueError("Unknown or excessive requests")
    jobs = {}
    for key in codes:
        item = catalog[key]
        ref = (item["file"], item["sheet"], item["dataset_hash"])
        jobs.setdefault(ref, []).append(key)
    replies = {}
    for (filename, sheet, snapshot), keys in jobs.items():
        if len(keys)>8:
            raise ValueError("At most eight probes on one worksheet per call")
        path = sandbox_root(REPO_ROOT / "workspace/inputs" / filename)
        profile = build_default_registry().register_table(path, sheet_name=sheet)
        plan = Plan(dataset_hash=snapshot, requests=[catalog[k]["request"] for k in keys])
        data = await execute(profile, path, sheet, plan)
        if len(data["receipts"]) != len(keys):
            raise ValueError("Duplicate catalog requests")
        for k, receipt in zip(keys, data["receipts"]):
            replies[k] = dict(id=receipt["id"], result=receipt["result"], applicable=receipt["applicable"],
                              limitations=receipt["limitations"])
    return replies


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("codes", nargs="+")
    opts = parser.parse_args()
    print(json.dumps(asyncio.run(ask(opts.codes, load_catalog())), ensure_ascii=False, allow_nan=False))
