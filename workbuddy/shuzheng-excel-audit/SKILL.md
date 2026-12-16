---
name: shuzheng-excel-audit
description: 数证，核验 Excel 中的业务判断。适合 ZIP 内 TASK.txt 与 data.xlsx、渠道均值倍率、分层等权差、字段能否支持结论。通过本地统计 MCP 一次取得证据。编辑和绘图不适用。
---

# 取证

遵循宿主表格规则。只用当轮附件及回执，不查历史、答案目录、记忆或无关文件。只安排一个执行者。若要求委派，把任务编号和以下命令交给执行者，主代理不并行读表。

若 TASK.txt 的 task_id 是 32 位小写十六进制，调用一次下列入口，用实际编号替换 ID。无需查找目录、复制文件、阅读源码或安装依赖。其他输入不能拼入命令。

```sh
~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket ID
```

编号绑定发放包的工作簿快照。成功后，columns 是全表字段清单，rows 为行数。逐项核对 applicable、limitations、excluded_rows 及组别。优先使用未按六位小数舍入的 treated_mean、control_mean、treated_over_control、treated_minus_control 和 equal_weight_treated_minus_control。差的方向是 treated_group 减 control_group，题意相反时取负。null 表示无法从该统计量判定。按题意独立判断，只引用本次支持该题的 id，原样返回 run。

数据范围、精度和字段已覆盖时直接作答，不重复计算或另开子代理。仅补查确有缺口的内容。若宿主要求复核，注明范围。调用失败不得引用旧证据或自编编号。若任务没有上述编号，使用本机原有的普通工作簿入口（如已安装），只处理本轮授权的文件。
