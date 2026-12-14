"""Prepare paired Excel tasks; score saved, partial host replies without contacting providers."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
from zipfile import ZipFile, ZIP_DEFLATED

from core.security import sandbox_root
from evals.challenge_catalog import OUT, FILES, REPO_ROOT
from evals.challenge_cases import references

ROLES = {"Astra": "AB", "Gemini": "BA", "DeepSeek": "AB", "Doubao": "BA"}
BLOCKS = {
    "B": "01_租车运营", "P": "02_电厂出力", "E": "03_房产定价",
    "M": "04_市场联动", "F": "05_跨公司财报",
}
NOTES = {
    "B": "Bike 表。group=1 为工作日，0 为周末或节假日。period 为六小时时段，orders 为该小时租车订单。每条观测等权，不补缺失小时。差值统一为工作日减非工作日。",
    "P": "默认只用 Sheet1、保留重复行。跨页问题查看五张表。PE 为平均净出力 MW，AT 为气温，V 为排气真空，AP 为气压，RH 为相对湿度。所有高低分组均按全表中位数划分。",
    "E": "工作表1，X1 时间，X2 房龄，X3 距捷运站米数，X4 便利店数，X5 纬度，X6 经度。Y 为每坪单价（万新台币），1 坪按 3.3 平方米。近、少、前均为低组。",
    "M": "orjinal data 表的前两行是表头。B 列 ISE 为本币，C 列同名 ISE 为美元。按日期升序，以表中小数为准，0.0001 为 1 基点。除题目明示，保留零值，不年化、不复利。仅核对历史表内关系。",
    "F": "十份表均取 Revenue 页。基期、本期分别为公司自身 FY2023、FY2024，单位万美元。增速分母为基期，合计只做样本金额相加。若缺文件先请求补齐。不得外查。",
}
RULES = """逐题核验以下经营分析判断。仅用提供的 Excel，允许自行用 Python、表格工具、计算器。禁止联网找答案或读取别组。
先检查文件、表头和口径。若客户端不能读表，请报告无法运行并停止，不要把技术失败算成证据不足。
以未舍入值比较。分位数按 Excel PERCENTILE.INC 线性插值，缩尾用界值替换。IQR 剔除严格超出 [Q1−1.5IQR,Q3+1.5IQR] 的值。
高低分组统一按全样本中位数，低组含等号，分层后不重新取切点。相关均指 Pearson。
verified 成立，contradicted 有反证，insufficient 给定材料无法确定。复合判断任一项被反驳即为 contradicted。
请保留自己的独立判断。reason 给出证据所在页和关键数字、分母或缺失依据。不要写长篇推理。
"""
SOURCES = """本批为探索性开发题，主张由出题人根据公开观测构造，并非原机构的结论。题目含数据探索后选取的阈值和分层，不能用于推断普遍因果或模型总体表现。
UCI 数据按 CC BY 4.0（https://creativecommons.org/licenses/by/4.0/）注明出处。
Bike.xlsx 由 H. Fanaee-T 的 Bike Sharing 的 hour.csv 选取 instant、workingday、hr、cnt，hr 映射到六小时段，字段重命名。https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
Plant.xlsx 为 P. Tüfekci、H. Kaya 的 Combined Cycle Power Plant 原始 Folds5x2_pp.xlsx 改文件名。https://archive.ics.uci.edu/dataset/294/combined+cycle+power+plant
Estate.xlsx 为 I.-C. Yeh 的 Real Estate Valuation 原表改文件名。https://archive.ics.uci.edu/dataset/477/real+estate+valuation+data+set
Market.xlsx 为 O. Akbilgic 的 Istanbul Stock Exchange 原始 data_akbilgic.xlsx 改文件名。https://archive.ics.uci.edu/dataset/247/istanbul+stock+exchange
十家公司 Excel 是早期试跑的公开财报转录表，原始链接在各文件“来源”页，原百万美元乘 100 得万美元。未重新核验财报原文。"""


def load(path):
    path = sandbox_root(path)
    if path.stat().st_size > 1024*1024:
        raise ValueError("Oversized JSON")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def prompt(role, arm, block, key, catalog):
    rows = list(key["cases"].items())
    random.Random(block + arm).shuffle(rows)
    lines = [RULES, NOTES[block], "本轮所需文件 " + ", ".join(Path(f).name for f in FILES[block])]
    if arm == "B":
        lines += ["""可选工具：数证 Audit。可完全不用。根据需要自行决定请求哪些统计证据；不要为了测试而调用。
本地工具可用时在解压后的工具目录执行 python -m workflows.desk 代码1 代码2 （同一张表每次最多8项，可拆批）。
普通聊天端若需要，先只回复 REQUEST 和所需代码，让操作员传回相应的离线 MCP 回执，再独立完成。不要索要全部。
回执中 valid 是有限数值对数，excluded 包括非数值表头。row_multiset 是整表含重复行、忽略行序的指纹。
low/high 按因子中位数区分，strata 依次为分层列低、高组。iqr_mean 为剔除后均值，winsor_mean 为线性分位点缩尾均值。
回执不会给出裁决。used 只填写本题实际使用过的回执 id（ev_ 开头），未用填 []。mode 为 local（本机执行）、relay（请求后转交）、none（自主跳过）或 failed（尝试失败）。
""", "可请求的代码", "  ".join(f"{k} {v['label']}" for k,v in catalog.items() if k.startswith(block))]
    sample = dict(batch=key["batch"], role=role, arm=arm, block=block,
                  mode="none", model=None, tokens=None, seconds=None,
                  answers=[dict(id="题号", answer="英文状态", reason="简明依据", used=[])])
    lines += ["最终只输出一个 JSON，answers 放本轮全部作答。型号、总 Token、总秒数无实测填 null，不估算。"
              + ("本轮 mode 固定 none，used 固定 []。" if arm=="A" else ""),
              json.dumps(sample, ensure_ascii=False)]
    lines.extend(f"{k}  {row['question']}" for k,row in rows if k.startswith(block))
    return "\n\n".join(lines)


def package():
    catalog = load(OUT / "desk.json")
    bank = {k:load(OUT / (k+".json")) for k in catalog}
    cases = references()
    assert len(cases)==60 and len({v["question"] for v in cases.values()})==60
    # Give neither answer type nor construction order away in the public IDs.
    for block in BLOCKS:
        keys = sorted(k for k in cases if k.startswith(block))
        values = [cases[k] for k in keys]
        random.Random(109 + ord(block)).shuffle(values)
        cases.update(zip(keys,values))
    batch = hashlib.sha256(json.dumps([cases,bank,RULES,NOTES],sort_keys=True).encode()).hexdigest()[:16]
    key = dict(batch=batch, cases=cases, ids={k:v["id"] for k,v in bank.items()})
    sandbox_root(OUT/"private.json").write_text(json.dumps(key,ensure_ascii=False,indent=2),encoding="utf8")
    for role, order in ROLES.items():
        guide = f"""数证 Audit   /   {role}   /   {batch}
先做 01 租车运营。共五个独立专题，每个 12 题。两轮用同一个实际模型、档位、工具权限。仅用订阅客户端，不配 API。
① 解压，打开 01 目录。新建无项目记忆的临时对话，只上传 Excel 和 1-{order[0]}.txt。若无法上传文本就粘贴全文。
② 发送“请按任务文件独立完成核验，按指定格式回复。” 若模型主动发 REQUEST，只传回它点名的文件（同目录的 按需回执 文件夹，若平台不支持多附件就复制对应文本）。没有请求就不给。保留请求和首次回答。
③ 另开不继承上下文的会话，同样的 Excel 加 2-{order[1]}.txt。不要把整个压缩包或另一份结果给模型。每轮结束保存完整 JSON、模型实际名称和设置。如有重试也记录。
④ 先交回 01 的两份 JSON。继续 02 至 05 时每轮都开新会话，05 上传十张 Excel。若额度不足，保留已答题，续答只发剩余题。没有用量数据不要估计。
可选：有本地命令权限的 B 组可用单独提供的运行包实时取证。普通聊天直接按上述 REQUEST 方式即可，两种方式分别统计。回执是预先运行的工具结果，绝无参考答案。
不要把工具目录放到 A 组工作区。不支持读取 Excel 就记录失败，别改成手工提供计算结果。"""
        with ZipFile(sandbox_root(OUT/f"{role}-60.zip"),"w",ZIP_DEFLATED) as z:
            z.writestr("先读我.txt",guide)
            z.writestr("数据出处.txt",SOURCES)
            for b, name in BLOCKS.items():
                for f in FILES[b]:
                    z.write(sandbox_root(REPO_ROOT/"workspace/inputs"/f), name+"/"+Path(f).name)
                for i, arm in enumerate(order,1):
                    z.writestr(f"{name}/{i}-{arm}.txt",prompt(role,arm,b,key,catalog))
                for code, data in bank.items():
                    if code.startswith(b):
                        z.writestr(f"{name}/按需回执/{code}.txt",code+" "+json.dumps(data,ensure_ascii=False))
    with ZipFile(sandbox_root(OUT/"Local-Skill.zip"),"w",ZIP_DEFLATED) as z:
        for f in ["core/__init__.py","core/schema.py","core/mcp_client.py","core/security.py",
                  "core/office_io.py","configs/mcp_servers.yaml","workflows/__init__.py",
                  "workflows/probe.py","workflows/desk.py","skills/__init__.py",
                  "skills/skill_1_data_profiler/__init__.py","skills/skill_1_data_profiler/skill.py",
                  "skills/skill_2_stat_mcp/__init__.py","skills/skill_2_stat_mcp/engine.py",
                  "skills/skill_2_stat_mcp/distribution.py","skills/skill_2_stat_mcp/server.py"]:
            z.write(REPO_ROOT/f,f)
        z.write(OUT/"desk.json","configs/desk.json")
        for files in FILES.values():
            for f in files:
                z.write(REPO_ROOT/"workspace/inputs"/f,"workspace/inputs/"+f)
        z.writestr("requirements.txt","pydantic>=2\nnumpy>=1.24\npandas>=2\nscipy>=1.11\nopenpyxl>=3.1\npyyaml>=6\nmcp>=1,<2\njsonschema>=4.20\n")
        z.writestr("README.txt","仅供 B 组使用，Python 3.11+。在此文件所在目录使用独立环境运行 python -m pip install -r requirements.txt。使用本地命令时只打开此目录，提供 B 任务文本，让模型自行选择。证据在 workspace/outputs/probe_*/receipts.json。保留回执，勿混入作答 JSON 目录。不需模型密钥。\n"+SOURCES)
    print(batch,len(cases),len(bank))


def score(key, packets, *, roles=ROLES):
    rows = {}
    sessions = []
    for p in packets:
        role, arm, block, mode = (p[k] for k in ("role","arm","block","mode"))
        if (p["batch"]!=key["batch"] or role not in roles or arm not in ("A","B")
                or block not in BLOCKS or mode not in ("none","local","relay","failed")
                or (arm=="A" and mode!="none")):
            raise ValueError("Invalid batch or mode")
        for k in ("tokens","seconds"):
            if p.get(k) is not None and (type(p[k]) is not int or p[k]<0):
                raise ValueError("Invalid usage")
        valid = {eid for code,eid in key["ids"].items() if code.startswith(block)}
        sessions.append({k:p.get(k) for k in ("role","arm","block","mode","model","tokens","seconds")})
        dest = rows.setdefault(role+"-"+arm,{})
        for item in p["answers"]:
            ident = item["id"]
            if ident not in key["cases"] or not ident.startswith(block) or ident in dest:
                raise ValueError("Duplicate or unbound answer")
            used = item["used"]
            if not isinstance(used,list) or not set(used)<=valid or (used and mode in ("none","failed")):
                raise ValueError("Invalid evidence citation")
            if (item["answer"] not in ("verified","contradicted","insufficient")
                    or not isinstance(item["reason"],str) or not item["reason"].strip()):
                raise ValueError("Invalid answer")
            dest[ident] = dict(answer=item["answer"], reason=item["reason"], used=used, mode=mode)
    summary = {}
    truth = {k:v["reference"] for k,v in key["cases"].items()}
    for role in roles:
        a,b = [rows.get(role+"-"+arm,{}) for arm in "AB"]
        common = sorted(a.keys() & b.keys())
        for arm, group in zip("AB",(a,b)):
            summary[role+arm] = dict(submitted=len(group), pending=sorted(truth.keys()-group.keys()),
                correct=sum(v["answer"]==truth[k] for k,v in group.items()),
                false_pass=sum(truth[k]=="contradicted" and v["answer"]=="verified" for k,v in group.items()),
                false_cases=sum(truth[k]=="contradicted" for k in group),
                unsupported_pass=sum(truth[k]=="insufficient" and v["answer"]=="verified" for k,v in group.items()),
                cited=sum(bool(v["used"]) for v in group.values()))
        summary[role]=dict(paired=len(common),
            corrected=[k for k in common if a[k]["answer"]!=truth[k]==b[k]["answer"]],
            harmed=[k for k in common if a[k]["answer"]==truth[k]!=b[k]["answer"]])
    return dict(batch=key["batch"], summary=summary, sessions=sessions, answers=rows)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=["build","score"])
    if parser.parse_args().action=="build":
        package()
    else:
        folder=sandbox_root(REPO_ROOT/"workspace/inputs/challenge_returns")
        packets=[load(p) for p in sorted(folder.glob("*.json"))]
        if not packets:
            parser.error("No returned answers")
        report=score(load(OUT/"private.json"),packets)
        sandbox_root(OUT/"scores.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
        print(json.dumps(report["summary"],indent=2))
