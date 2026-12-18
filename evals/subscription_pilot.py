"""Prepare offline paired pilot packets and score partial subscription replies.

Run from the repository root. No provider credentials or network required.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from random import Random
from zipfile import ZipFile, ZIP_DEFLATED

from core.security import sandbox_root
from core.schema import VerdictStatus

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "workspace/inputs/financial10"
OUT = ROOT / "workspace/outputs/subscription_pilot"
ROLES = {"Astra": "AB", "Gemini": "BA"}
# Frozen pilot only. Reference arithmetic uses integer cross-products on disclosed amounts.
CASES = [
    ("AMZN", "本财年营收同比增长至少11%。", "ge", 11),
    ("MCD", "本财年营收同比增长约2%。", "round", 2),
    ("AAPL", "本财年营收同比增长低于2%。", "lt", 2),
    ("MSFT", "本财年营收同比增长超过15%。", "gt", 15),
    ("GOOG", "本财年营收同比增长约13%。", "round", 13),
    ("META", "本财年营收同比增长不超过22%。", "le", 22),
    ("TSLA", "本财年营收同比增长至少1%。", "ge", 1),
    ("KO", "本财年营收同比增长低于3%。", "lt", 3),
    ("UBER", "本财年营收同比增长超过18%。", "gt", 18),
    ("ABNB", "本财年营收同比增长约12%。", "round", 12),
    ("AMZN", "本财年欧洲地区营收同比增长至少11%。", "missing", 11),
    ("MSFT", "本财年第四季度营收同比增长超过15%。", "missing", 15),
]


def reference(base, current, op, threshold):
    if op == "missing":
        return "insufficient"
    delta = (current - base) * 100
    bound = threshold * base
    ok = {"ge": delta >= bound, "gt": delta > bound, "le": delta <= bound,
          "lt": delta < bound, "round": (2 * delta + base) // (2 * base) == threshold}[op]
    return "verified" if ok else "contradicted"


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_cases():
    from openpyxl import load_workbook
    from skills.skill_1_data_profiler.skill import build_default_registry

    rows = {}
    for i, (symbol, claim, op, threshold) in enumerate(CASES, 1):
        path = sandbox_root(INPUT / (symbol + ".xlsx"))
        profile = build_default_registry().register_table(path, sheet_name="Revenue")
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            header, (ticker, base, current) = list(book["Revenue"].values)
            notes = dict(book["来源"].values)
        finally:
            book.close()
        if (header != ("company_id", "base_revenue_wan", "current_revenue_wan")
                or symbol != ticker or type(base) is not int or type(current) is not int
                or base <= 0 or notes["基期"] != "FY2023" or notes["本期"] != "FY2024"):
            raise ValueError("Unexpected pilot input")
        rows[f"P{i:02}"] = dict(symbol=symbol, claim=claim, base=base, current=current,
                                source=notes["年报原文"], dataset_hash=profile.dataset_hash,
                                reference=reference(base, current, op, threshold))
    return rows


def collect(row):
    from core.claim_semantics import HostPlan
    from core.llm_router import LLMRouter
    from workflows.state_machine import AuditWorkflowRunner

    plan = HostPlan(dataset_hash=row["dataset_hash"], raw_text=row["claim"],
                    base_col_id="col_02", current_col_id="col_03")
    result = AuditWorkflowRunner(router=LLMRouter(mock_mode=True)).run(
        data_path=INPUT / (row["symbol"] + ".xlsx"), sheet_name="Revenue",
        raw_claim=row["claim"], host_plan=plan)
    verdict = result["verdict"]
    if not verdict.invariants_passed or (not verdict.cited_evidence_ids and verdict.stop_reason != "UNBOUND_CLAIM"):
        raise RuntimeError("Incomplete audit")
    return dict(status=verdict.status.value, stop=verdict.stop_reason,
                evidence=verdict.key_findings)


def task(role, arm, rows, version, receipts):
    ids = sorted(rows)
    Random(314 if arm == "A" else 271).shuffle(ids)
    intro = f"""# 商业判断试跑 {role}-{arm} · {version}

请直接完成下列全部判断，只用本文件给出的信息，可使用本地计算器或代码。不联网，不读其他组材料。
每题独立核验。FY2023 为基期，FY2024 为本财年，单位为万美元，均为公司合并营收或净销售额。
以下数值逐行摘录自随包 Excel 的 Revenue 页，按公司自身财年比较。约数按题面精度四舍五入，
其余比较先用未舍入值。仅判断给定材料是否支持主张，不推测缺失明细。
verified 表示成立，contradicted 表示可反驳，insufficient 表示信息不足，limited 表示仅有限支持。
"""
    if arm == "B":
        intro += """附数证的本地工具核验记录。col_02 为基期，col_03 为本期。独立检查后作答，
可不同意工具结果。UNBOUND_CLAIM 只表示工具不能绑定命题。请保留你自己的结论。
"""
    sample = {"batch": version, "role": role, "arm": arm, "model": None,
              "tokens": None, "seconds": None,
              "answers": [{"id": "题号", "answer": "四种英文状态之一", "reason": "关键数字、计算或缺失字段"}]}
    intro += f"""
只返回一个合法 JSON 对象，不要 Markdown。结构如下，answers 复制为每题一项。
{json.dumps(sample, ensure_ascii=False)}
model 只填可核实的实际型号，不能确认则 null。tokens、seconds 仅填界面真实提供的本批总量，
拿不到填 null，不估算。不含个人信息、密钥、完整原始数据行。若只收到部分题，仅返回这些题。

"""
    blocks = []
    for key in ids:
        r = rows[key]
        block = f"## {key} · {r['symbol']}\n基期 {r['base']}，本期 {r['current']}。{r['claim']}"
        if arm == "B":
            block += "\n数证记录 " + json.dumps(receipts[key], ensure_ascii=False)
        blocks.append(block)
    return intro + "\n\n".join(blocks) + "\n"


def build():
    rows = read_cases()
    version = digest(rows)[:16]
    folder = sandbox_root(OUT / version)
    folder.mkdir(parents=True, exist_ok=True)
    receipts = {}
    for key, row in rows.items():
        path = sandbox_root(folder / (key + ".json"))
        if not path.exists():
            receipt = collect(row)
            path.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        receipts[key] = json.loads(path.read_text(encoding="utf-8"))
    batch = digest([version, receipts])[:16]
    private = dict(batch=batch, rows=rows, receipts=receipts)
    sandbox_root(OUT / "private.json").write_text(json.dumps(private, ensure_ascii=False, indent=2), encoding="utf-8")
    for role, order in ROLES.items():
        guide = f"""订阅试跑 · {role} · {batch}
无需 API Key，无需安装。请打开订阅客户端，选择计划测试的模型和思考档位，记下界面显示的真实名称。
1. 新开临时对话，只上传 1-{order[0]}.txt，发送“按附件完成全部题，只返回指定 JSON”。保存完整回复。
2. 另开不继承上下文、无共享项目记忆的临时对话，只上传 2-{order[1]}.txt，重复操作。不要上传整个压缩包。
3. 直接发回两段原始 JSON 或两个文本文件，附实际模型名称、思考档位。没有用量统计留空。不要发送账号或密钥。
若额度不足就暂停，保留已答内容和批次号，恢复时只提交同一文件的说明和未答题块。不要覆盖第一次答案。
两组均使用相同的 Excel 摘录，Excel 子目录只供结束后查验。不要在同一对话接着做另一组。
"""
        with ZipFile(sandbox_root(OUT / (role + ".zip")), "w", ZIP_DEFLATED) as z:
            z.writestr("先读我.txt", guide)
            for idx, arm in enumerate(order, 1):
                name = f"{idx}-{arm}.txt"
                content = task(role, arm, rows, batch, receipts)
                z.writestr(name, content)
                sandbox_root(OUT / (role + "-" + name)).write_text(content, encoding="utf-8")
            for symbol in sorted({r["symbol"] for r in rows.values()}):
                z.write(sandbox_root(INPUT / (symbol + ".xlsx")), "Excel/" + symbol + ".xlsx")
    print(batch, len(rows), "cases", list(ROLES))


def merge(private, packets):
    answers = {}
    meta = {}
    for packet in packets:
        role, arm = packet["role"], packet["arm"]
        if role not in ROLES or arm not in ("A", "B") or packet["batch"] != private["batch"]:
            raise ValueError("Unexpected participant, arm or batch")
        tag = role + "-" + arm
        model = packet.get("model")
        if model is not None and (not isinstance(model, str) or len(model) > 120):
            raise ValueError("Invalid model label")
        for field in ("tokens", "seconds"):
            x = packet.get(field)
            if x is not None and (type(x) is not int or x < 0):
                raise ValueError("Invalid usage")
        meta.setdefault(tag, []).append({k: packet.get(k) for k in ("model", "tokens", "seconds")})
        for item in packet["answers"]:
            key = item["id"]
            if key not in private["rows"] or key in answers.setdefault(tag, {}):
                raise ValueError("Unknown or repeated answer")
            status = VerdictStatus(item["answer"]).value
            reason = item["reason"]
            if not isinstance(reason, str) or not reason.strip() or len(reason) > 1000:
                raise ValueError("Missing or excessive reason")
            answers[tag][key] = dict(answer=status, reason=reason)
    summary = {}
    truth = {k: r["reference"] for k, r in private["rows"].items()}
    for role in ROLES:
        pair = {}
        for arm in "AB":
            tag = role + "-" + arm
            pred = {k: v["answer"] for k, v in answers.get(tag, {}).items()}
            pair[arm] = pred
            summary[tag] = dict(n=len(pred), pending=sorted(truth.keys() - pred.keys()),
                                correct=sum(truth[k] == v for k, v in pred.items()),
                                false_pass=sum(truth[k] == "contradicted" and v == "verified" for k, v in pred.items()),
                                false_cases=sum(truth[k] == "contradicted" for k in pred),
                                abstained=list(pred.values()).count("insufficient"))
        a, b = pair["A"], pair["B"]
        ids = sorted(a.keys() & b.keys())
        summary[role] = dict(paired=len(ids), corrected=[k for k in ids if a[k] != truth[k] == b[k]],
                             harmed=[k for k in ids if a[k] == truth[k] != b[k]])
    return dict(batch=private["batch"], summary=summary, metadata=meta, answers=answers)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "score"])
    args = parser.parse_args()
    if args.action == "build":
        build()
        return
    folder = sandbox_root(ROOT / "workspace/inputs/pilot_returns")
    packets = []
    for path in sorted(folder.glob("*.json")):
        if sandbox_root(path).stat().st_size > 256000:
            raise ValueError("Oversized response")
        packets.append(json.loads(path.read_text(encoding="utf-8-sig")))
    private = json.loads(sandbox_root(OUT / "private.json").read_text(encoding="utf-8"))
    result = merge(private, packets)
    sandbox_root(OUT / "scores.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"], indent=2))


if __name__ == "__main__":
    main()
