"""Repackage the frozen 60 cases into progressively more involved paired sessions."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from core.security import sandbox_root
from evals.challenge60 import OUT, FILES, ROLES, SOURCES, REPO_ROOT, load, prompt, score

DEST = OUT / "progressive"
SOURCE = "433339e4f600aa1b"
LEVELS = [
    ("房产基础", "E", [10, 2, 3, 11, 6, 12], "单位换算、分母、字段是否充分"),
    ("运营大表", "B", [10, 1, 3, 9, 12, 4], "万行记录、时段比较、尾部贡献"),
    ("估值复核", "E", [7, 1, 8, 9, 5, 4], "相关性、异常值处理、分层比较"),
    ("运营压力测试", "B", [2, 7, 5, 6, 11, 8], "统一权重、稳健性、混杂因素"),
    ("市场联动", "M", [7, 2, 6, 11, 4, 1, 5, 12, 10, 8, 9, 3], "双层表头、时间错位、联动解释"),
    ("电厂多表", "P", [2, 6, 12, 1, 9, 11, 8, 5, 7, 10, 3, 4], "跨页重复、分层、方向变化"),
    ("财报综合", "F", [6, 8, 4, 2, 3, 1, 9, 11, 5, 12, 10, 7], "十份文件、加权增长、时间和并表口径"),
]


def stages():
    return {f"L{i}": (title, block, [f"{block}{n:02}" for n in nums], focus)
            for i, (title, block, nums, focus) in enumerate(LEVELS, 1)}


def build_key(key):
    ids = [k for _, _, group, _ in stages().values() for k in group]
    if key["batch"] != SOURCE or len(set(ids)) != len(ids) or set(ids) != set(key["cases"]):
        raise ValueError("Stage map requires the original, complete 60-case batch")
    return dict(key, batch=SOURCE+"-L7v1")


def guide(role, order):
    return f"""数证 Audit  /  {role}  /  七关进阶版
本次只做这一版。做过旧版相同题目的请先说明，避免重复测算。使用同一实际型号和档位，每轮单独开临时对话。
先做 L1 的两轮。确认能读取工作簿、能保存回复后依次推进。做完一关即交回，不必等全部完成。
全程 7 关、14 次独立对话。A 是普通分析，B 可自选统计取证。两轮都允许常用分析工具。

每关操作
1. 打开关卡目录。仅上传本关 Excel 和 1-{order[0]}.txt。若不能上传 TXT，粘贴全文。不要上传整个包或操作说明。
2. 发送“请直接读取所附 Excel，按任务文件独立完成本关，按指定格式返回。”
3. 仅在模型发出 REQUEST 时，从本关“按需回执”中交给它点名的文件。若没请求，直接保留回答，不引导它调用。
4. 保存首次回答。打开全新、无共享记忆的对话，上传同样的 Excel 与 2-{order[1]}.txt，重复操作。不要复用前次对话或答案。
5. 两份原始结果和取证请求记录一起发回，附实际模型、档位、读表失败或重试情况。不会保存 JSON 时可直接复制完整回复。没有真实用量就填 null。
6. L7 需十张 Excel，可分批上传同一轮，所有表到齐才发任务。无法读表算技术失败，不要猜数。额度不足时停在关卡之间。
普通客户端无需 API 或安装。支持终端的 B 组可另用 Local-Skill.zip，不能向 A 组开放工具目录。实际运行与转交回执分开记录。
不要看其他同伴的答案或参考结果，全部测完再交流。"""


def make():
    sandbox_root(DEST).mkdir(exist_ok=True)
    key = build_key(load(OUT/"private.json"))
    catalog = load(OUT/"desk.json")
    roster = []
    for role, order in ROLES.items():
        archive = sandbox_root(DEST / f"{role}-L1-L7.zip")
        tracker = [f"数证 Audit · {role}    实际型号 ______    思考档位 ______"]
        with ZipFile(archive, "w", ZIP_DEFLATED) as z:
            z.writestr("00_先读我.txt", guide(role, order))
            z.writestr("数据出处.txt", SOURCES)
            for level, (title, block, ids, focus) in stages().items():
                folder = level+"_"+title
                tracker.append(f"{folder}  {len(ids)}题  {focus}    □ 第一轮  □ 第二轮  □ 已回传")
                files = FILES[block]
                for f in files:
                    z.write(sandbox_root(REPO_ROOT/"workspace/inputs"/f), folder+"/"+Path(f).name)
                names = []
                for idx, arm in enumerate(order, 1):
                    task = prompt(role, arm, block, dict(key, cases={}), catalog)
                    task = task.replace('"block": "'+block+'"', '"block": "'+block+'", "stage": "'+level+'"')
                    task += f"\n\n本轮共 {len(ids)} 题。请按以下顺序独立核验。\n\n"
                    task += "\n\n".join(k+"  "+key["cases"][k]["question"] for k in ids)
                    z.writestr(f"{folder}/{idx}-{arm}.txt", task)
                    names.append(f"{role}-{level}-{arm}.json")
                z.writestr(folder+"/回传说明.txt", f"本关每轮上传 {len(files)} 份 Excel 和一份任务。两轮要开不同对话。\n第一轮保存为 {names[0]}\n第二轮保存为 {names[1]}\n另附模型实际名称、档位、REQUEST 记录和异常说明。")
                for code in catalog:
                    if code.startswith(block):
                        receipt = load(OUT/(code+".json"))
                        if key["ids"][code] != receipt["id"]:
                            raise ValueError("Inconsistent receipt")
                        z.writestr(f"{folder}/按需回执/{code}.txt",code+" "+json.dumps(receipt,ensure_ascii=False))
            z.writestr("01_进度清单.txt","\n\n".join(tracker))
        roster.append(archive)
    with ZipFile(sandbox_root(DEST/"Audit-4-L1-L7.zip"),"w", ZIP_DEFLATED) as z:
        for archive in roster:
            z.write(archive, archive.name)
        z.write(OUT/"Local-Skill.zip","Local-Skill.zip")
        z.writestr("分发说明.txt","只向每人转发对应的独立 ZIP。Local-Skill.zip 只供有本地命令权限的 B 组选用。\n\n"+message())


def message():
    return """请帮忙测数证 Audit。解压后先看 00_先读我.txt，只用对应版本。请先完成 L1 的两轮，各开一个无记忆对话。只传本关 Excel 和当轮 TXT。没有 REQUEST 就不要给回执。把首次两份回答、实际模型和档位发回，再按 L2 到 L7 顺序逐关测，每关单独交回。额度不够可以暂停，不需要密钥。"""


def evaluate(key, packets, *, roles=ROLES):
    key = build_key(key)
    grouped = {s: [] for s in stages()}
    for packet in packets:
        stage = packet.get("stage")
        if stage not in grouped or not packet["answers"]:
            raise ValueError("Missing stage or empty reply")
        _, block, ids, _ = stages()[stage]
        if packet["block"] != block or any(item["id"] not in ids for item in packet["answers"]):
            raise ValueError("Answer outside assigned stage")
        grouped[stage].append(packet)
    result = score(key, packets, roles=roles)
    result["stages"] = {}
    for level, (_, _, ids, _) in stages().items():
        subset = dict(key, cases={k:key["cases"][k] for k in ids})
        result["stages"][level] = score(subset, grouped[level], roles=roles)["summary"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["build","score"])
    if parser.parse_args().action == "build":
        make()
    else:
        folder = sandbox_root(REPO_ROOT/"workspace/inputs/progressive_returns")
        files = sorted(folder.glob("*.json"))
        if not files:
            parser.error("No returned answers")
        result = evaluate(load(OUT/"private.json"), [load(f) for f in files])
        sandbox_root(DEST/"scores.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps({s:{r:m[r]["paired"] for r in ROLES} for s,m in result["stages"].items()}))
