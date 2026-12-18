"""Compile a workbook-bound request catalog. No question IDs or labels enter the MCP."""
from __future__ import annotations

import asyncio
import json

from core.security import sandbox_root
from workflows.desk import REPO_ROOT, ask, build_default_registry

OUT = REPO_ROOT / "workspace/outputs/challenge60"
FIRMS = "AAPL MSFT GOOG AMZN META TSLA KO UBER ABNB MCD".split()
FILES = {"B": ["challenge60/Bike.xlsx"], "E": ["challenge60/Estate.xlsx"],
         "P": ["challenge60/Plant.xlsx"], "M": ["challenge60/Market.xlsx"],
         "F": [f"financial10/{s}.xlsx" for s in FIRMS]}


def catalog():
    entries = {}
    snapshots = {}

    def register(code, label, section, sheet, col=None, factor=None, tool="inspect_data", index=0, **args):
        filename = FILES[section][index]
        ref = (filename, sheet)
        if ref not in snapshots:
            profile = build_default_registry().register_table(REPO_ROOT / "workspace/inputs" / filename,
                                                              sheet_name=sheet)
            snapshots[ref] = profile.dataset_hash
        if col:
            args["target_col_id"] = f"col_{col:02}"
        if factor:
            args["factor_col_id"] = f"col_{factor:02}"
        entries[code] = dict(file=filename, sheet=sheet, dataset_hash=snapshots[ref], label=label,
                             request=dict(tool=tool, args=args))

    register("B1", "订单分布", "B", "Bike", 4)
    for num, metric in enumerate(["mean", "median"], 2):
        register(f"B{num}", f"分时段与整体 {metric} 差", "B", "Bike", 4, tool="group_compare",
                 group_col_id="col_02", stratify_col_id="col_03", metric=metric)
    for num, method in enumerate(["trim_top_1pct", "drop_outliers_iqr", "winsorize_5pct"], 4):
        register(f"B{num}", method, "B", "Bike", 4, tool="sensitivity_check",
                 group_col_id="col_02", method=method)
    for j, label in enumerate(["单价分布", "单价与房龄", "单价与距离", "单价与商店数", "单价与日期"], 1):
        register(f"E{j}", label, "E", "工作表1", 8, [None,3,4,5,2][j-1])
    for j in range(1, 6):
        register(f"P{j}", f"Sheet{j} 出力分布和行指纹", "P", f"Sheet{j}", 5)
    for j, name in enumerate(["AT", "V", "AP", "RH"], 1):
        register(f"P{j+5}", "出力与"+name, "P", "Sheet1", 5, j)
    register("PX", "按 AT 分层看 RH 与出力", "P", "Sheet1", 5, 4, stratify_col_id="col_01")
    register("PZ", "按 AT 分层看出力与 RH（目标 RH）", "P", "Sheet1", 4, 5, stratify_col_id="col_01")
    register("PY", "按 AT 分层看 V 与出力", "P", "Sheet1", 5, 2, stratify_col_id="col_01")
    register("EX", "按距离分层看商店数与单价", "E", "工作表1", 8, 5, stratify_col_id="col_04")
    register("EY", "按距离分层看房龄与单价", "E", "工作表1", 8, 3, stratify_col_id="col_04")
    register("P0", "Sheet1 重复行", "P", "Sheet1")
    for j, name in enumerate(["本币", "美元", "SP", "DAX", "FTSE", "NIKKEI", "BOVESPA", "EU", "EM"], 2):
        register(f"M{j}", name+"分布", "M", "orjinal data", j)
        if j != 3:
            register(f"MX{j}", "美元 ISE 与"+name, "M", "orjinal data", 3, j)
    for i, name in enumerate(FIRMS):
        for col in [2, 3]:
            register(f"F{i}{col}", f"{name} FY202{col+1} 金额", "F", "Revenue", col, tool="aggregate",
                     index=i, metric="sum")
    return entries


async def prepare():
    folder = sandbox_root(OUT)
    folder.mkdir(parents=True, exist_ok=True)
    entries = catalog()
    sandbox_root(folder / "desk.json").write_text(json.dumps(entries, ensure_ascii=False), encoding="utf8")
    for sheet in dict.fromkeys((v["file"], v["sheet"]) for v in entries.values()):
        keys = [k for k,v in entries.items() if (v["file"], v["sheet"]) == sheet]
        for i in range(0, len(keys), 8):
            batch = keys[i:i+8]
            replies = await ask(batch, entries)
            for key, data in replies.items():
                sandbox_root(folder / (key+".json")).write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
            print(batch, flush=True)


if __name__ == "__main__":
    asyncio.run(prepare())
