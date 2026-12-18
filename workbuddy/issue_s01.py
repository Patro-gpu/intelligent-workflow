"""Produce one fresh local S01 ticket per model, without precomputing any evidence."""
from workflows.blind_probe import issue, REPO_ROOT

TASK = """仅使用本包 data.xlsx 的 Data 页。方法自选，保持默认工具设置。只在当前任务的空目录处理附件。不扫描上级或其他目录，不读取记忆、历史对话、旧答案或其他回执。首次取得可覆盖题目的统计量后直接使用，仅在缺项或平台要求时复核。
每行一个批发客户。Channel 1 是 Horeca，2 是零售。Region 为地区，各商品列是年度采购金额。用未舍入数值判断。
S01Q1 零售的 Grocery 均值至少是 Horeca 的 4 倍吗？给出两个均值和倍率。
S01Q2 各地区各占 1/3，Horeca 的 Fresh 等权均值比零售至少高 5500 吗？给出各地区差和等权差。
S01Q3 零售的 Grocery 总毛利至少是 Horeca 的 3 倍吗？给出比值或缺失字段。
只在聊天回复一个 JSON 对象，不创建答案文件。含 task_id、actual_model、run、answers。run 仅填本轮工具返回的运行编号，没有则 null。answers 为数组，每题写 id、answer（verified/contradicted/insufficient）、reason（给出核算依据）、used（本轮实际引用的工具证据编号，没有填 []）。"""
QUERIES = [("Grocery", "Channel"), ("Fresh", "Channel", "Region")]


def make_package(label):
    return issue(REPO_ROOT / "workspace/inputs/real4-v1/S01.xlsx", "Data", QUERIES, TASK, label)


if __name__ == "__main__":
    for model in ("HY4", "GLM53Flash"):
        _, package = make_package("R3_" + model)
        print(package)
