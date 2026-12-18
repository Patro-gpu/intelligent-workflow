"""One participant-neutral archive. Each model/configuration gets a separate return folder."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from core.security import sandbox_root
from evals.progressive import DEST, OUT, REPO_ROOT, evaluate, load, stages

GUIDE = """数证 Audit  |  通用七关版

任选手边能直接读 Excel 的 AI，无需安装或 API。先完成 L1 的两轮就可以交回。
一个人可以测多个模型。每换一个客户端、型号或思考档位，换一个编号，单独保存。已测过相同题的配置不必重测。
编号用自选的 4 个英文字母加 4 个数字，例如 KITE4827。不要使用姓名、手机或账号。

1. 打开 L1 文件夹。编号末位为奇数先 A 后 B，偶数先 B 后 A。两轮保持同一模型、档位和普通分析权限。
2. 开一个无记忆的新对话，只上传本关 Excel 和当轮的 A.txt 或 B.txt。不能上传 TXT 就粘贴全文。
   发送“请读取所附 Excel，按任务文件独立核验，按指定格式回复。”
3. B 轮只有模型主动发 REQUEST，才从本关“按需回执”中转交它点名的文件。不要提醒它调用。
4. 保留首次完整回答。另开无共享记忆的新对话，上传同样的 Excel 和另一份 TXT，重复以上操作。
5. 把编号、平台、实际模型名、档位、两轮原始回复和 REQUEST 记录一起交回。可直接复制聊天回复，勿修改 JSON。
   若界面只显示“自动”，如实记录自动。没有用量则留空。不能读表请报告技术失败，别猜答案。
6. 有时间再依次测 L2 至 L7，每关都另开两次对话。L7 的十份表可分批上传，文件齐了再发送任务。
不要上传整个包、说明书、进度表或其他轮次的答案。只用提供的公开表格，不要发个人资料或密钥。
"""
FORM = """每种模型配置单独复制一份。回传时请把两轮原始回复附在后面。
测试编号（四个英文字母加四位数字）：
平台或客户端：
界面显示的模型名称（不清楚填“自动”或“未知”）：
思考档位或模式：
关卡：
实际顺序（AB 或 BA）：
模型请求过哪些回执：
读表失败、重试、自动切换模型等情况：
"""


def build():
    source = sandbox_root(DEST / "Astra-L1-L7.zip")
    target = sandbox_root(DEST / "Audit-Universal-L1-L7.zip")
    with ZipFile(source) as src, ZipFile(target, "w", ZIP_DEFLATED) as out:
        out.writestr("00_先读我.txt", GUIDE)
        out.writestr("02_回传模板.txt", FORM)
        for name in src.namelist():
            if name == "00_先读我.txt":
                continue
            data = src.read(name)
            part = Path(name).name
            if part in ("1-A.txt", "2-B.txt"):
                name = name.replace(part, part[2:])
                data = data.replace(b'"role": "Astra"', b'"role": "Open"')
            elif part == "01_进度清单.txt":
                data = data.replace(b"Astra", b"Open")
            elif part == "回传说明.txt":
                level = name.split("_")[0]
                data = f"按编号末位奇数先 A、偶数先 B。分别保存为 {level}-A.json 与 {level}-B.json。请在同一编号下单独归档并附回传模板。"
            out.writestr(name, data)
    print(target.name)


def evaluate_entry(key, identifier, info, packets):
    if not re.fullmatch("[A-Z]{4}[0-9]{4}", identifier) or not packets:
        raise ValueError("Expected a unique test identifier and responses")
    fields = ("platform", "model", "setting", "order")
    if any(not isinstance(info.get(k), str) or not info[k].strip() for k in fields):
        raise ValueError("Incomplete test metadata")
    if info["order"] not in ("AB", "BA"):
        raise ValueError("Invalid order")
    report = evaluate(key, packets, roles=("Open",))
    report["identity"] = {k: info[k] for k in fields}
    labels = {p.get("model") for p in packets if p.get("model")}
    report["check_model"] = len(labels | {info["model"]}) > 1 or info["model"] in ("未知", "自动")
    return report


def score_all():
    root = sandbox_root(REPO_ROOT / "workspace/inputs/open_returns")
    key = load(OUT / "private.json")
    results = {}
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        sandbox_root(folder)
        packets = [load(f) for f in sorted(folder.glob("*.json")) if f.name != "info.json"]
        results[folder.name] = evaluate_entry(key, folder.name, load(folder/"info.json"), packets)
    if not results:
        raise ValueError("No responses")
    sandbox_root(DEST/"open_scores.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
    for ident, report in results.items():
        print(ident, {s:report["stages"][s]["Open"]["paired"] for s in stages()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build","score"])
    if parser.parse_args().action == "build":
        build()
    else:
        score_all()
