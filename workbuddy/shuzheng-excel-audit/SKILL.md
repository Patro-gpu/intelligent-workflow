---
name: shuzheng-excel-audit
description: 数证，核验 Excel 工作簿中的量化业务判断（verified/contradicted/insufficient）。适合含 task_id 的 ZIP 任务包（TASK.txt 与 data.xlsx）以及一般 Excel 的分组均值/中位数/合计对比、占比与差值、分层等权差、稳健性检验及字段能否支持结论。通过本地确定性统计 MCP 一次取得可追溯证据，避免逐格写公式。编辑表格和绘图不适用。
---

# 取证

遵循宿主表格规则。只用当轮附件及回执，不查历史、答案目录、记忆或无关文件。只安排一个执行者，不并行读表，也不在取得覆盖题意的数证回执后再另开表格子代理重复计算。

若 TASK.txt 含 32 位小写十六进制 `task_id`，无需查找目录、复制文件、阅读源码或安装依赖，严禁将无关输入拼入命令：

1. **已登记任务包**（TASK.txt 无 `mode=open`）：调用一次下列入口（用实际编号替换 `ID`）：

```sh
~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket ID
```

2. **开放自主规划任务包**（TASK.txt 标注 `mode=open`）：
   - 先只读查询安全字段清单、低基数离散值与 `dataset_hash`：
     ```sh
     ~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket --inspect ID
     ```
   - 再根据字段清单和题目构造受限 `Plan` JSON（仅限 `inspect_data` / `aggregate` / `group_compare` / `sensitivity_check`，使用 `col_id`、枚举指标与最多 3 个标量 `filters`，上限 8 条请求；分组求和或占比优先用 `aggregate` 的 `metric="sum"` 加 `filters`，避免用均值乘行数近似），一次性执行取证：
     ```sh
     ~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket --plan ID '<PLAN_JSON>'
     ```

编号绑定发放包的工作簿快照，且禁止跨会话复用；若返回失效或拒绝错误，须如实报告并请操作者重新发包，不得引用旧证据或自编编号。

成功后，`columns` 是全表字段清单，`rows` 为行数。逐项核对 `applicable`、`limitations`、`excluded_rows` 及组别。优先使用未按六位小数舍入的 `exact_value`、`treated_mean`、`control_mean`、`treated_over_control`、`treated_minus_control` 和 `equal_weight_treated_minus_control`。差的方向是 `treated_group` 减 `control_group`，题意相反时取负并在理由中保持符号与口径一致；`p_value` 为 `0` 时须写明为回执显示精度下的数值。`null` 表示无法从该统计量判定。按题意独立判断，缺少关键字段直接判 `insufficient`（`used` 填 `[]`），只引用本次支持该题的 `id`，原样返回 `run`。

数据范围、精度和字段已覆盖时直接作答，不重复计算。若任务没有上述 `task_id`，使用本机原有的普通工作簿入口（如已安装），只处理本轮授权的文件。
