"""Issue the three remaining registered workbook comparisons for each host."""
from workbuddy.issue_s01 import TASK
from workflows.blind_probe import REPO_ROOT, issue


def make_package(case, model):
    queries = {
        "S02": [("Comments", "StatusType")] * 2,
        "S03": [("LineAmountGBP", "CreditInvoice"), ("LineAmountGBP", "Date")],
        "S04": [("AbsenceHours", "WeekdayCode")] * 2,
    }[case]
    metrics = ["mean", "mean" if case == "S03" else "median"]
    source = REPO_ROOT / "workspace/outputs/real4-v1/任务包" / case / "A/任务.txt"
    lines = source.read_text(encoding="utf8").splitlines()
    questions = [line for line in lines if line.startswith(case + "Q")]
    if len(questions) != 3:
        raise ValueError("Incomplete task")
    scope, = [line for line in lines if line.startswith("数据范围")]
    text = "\n".join([TASK.splitlines()[0], scope, "按未舍入数值判断，金额可保留到分。",
                      *questions, TASK.splitlines()[-1]])
    return issue(REPO_ROOT / f"workspace/inputs/real4-v1/{case}.xlsx", "Data",
                 queries, text, f"R3b_{model}_{case}", metrics=metrics)
