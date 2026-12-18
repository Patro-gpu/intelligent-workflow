# WorkBuddy 本机单次取证

在 macOS 的项目 Python 环境中运行 `python workbuddy/install.py`。它更新用户目录里的 `shuzheng-excel-audit` 技能和本地入口，保留已有普通工作簿脚本。

## 两种受控发包模式

1. **预登记计划模式（`issue` / R3b 基线）**：运行 `MOCK_MODE=true python -m workbuddy.issue_s01` 或 `workbuddy.issue_remaining` 生成独立 ZIP。源表位于 `workspace/inputs/real4-v1/`（如 `S01.xlsx` 来自 Cardoso 2013，[UCI Wholesale customers](https://doi.org/10.24432/C5030X)，CC BY 4.0）。发包阶段登记工作表、字段与查询计划，统计量在首次调用时经真实 stdio MCP 生成；该模式仅衡量已登记任务的自主工具选择与执行。
2. **一般 Excel 开放受限规划模式（`issue_open` + `workflows.auto_planner`）**：调用 `workflows.blind_probe.issue_open(workbook, sheet, task, label)` 生成不含预登记查询的 `mode=open` 任务包。宿主先执行 `ticket --inspect ID` 只读获取安全列清单、低基数离散值与 `dataset_hash`，再提交受限 `Plan` JSON（限定 `inspect_data` / `aggregate` / `group_compare` / `sensitivity_check`、`col_id`、枚举指标与最多 3 个标量 `filters`，上限 8 条）经 `ticket --plan ID '<JSON>'` 走真实 stdio MCP 一次取证。本地离线/无模型流水线亦可通过 `python -m workflows.auto_planner --data ... --sheet ... --task-file ...` 从一般 Excel 与问题自动生成受限计划并识别缺失概念。

每个包只对应一次独立测试。新窗口只上传一个 ZIP，不指定工具。模型只在聊天里输出 JSON。重测须重新发包，不要移动或改写原始包。包中没有程序、密钥、答案、回执或结果目录；参与者仍可直接读其中的 Excel 自行计算。

## 隔离、跨会话失效与离线审计

入口只接受任务编号与受限参数，严禁依赖模型自报模型名或会话号。发行记录绑定内容摘要，MCP 只登记本任务输入。进程锁（`fcntl.flock`）与独占 `started` 标志防止同编号并发重复执行；重入时校验宿主侧会话标识 / 调用工作目录 / 并发时间窗：

- **同一会话并发或窗内去重**：复用已核验回执并写入 `calls.jsonl`，不产生重复账本。
- **跨会话重用**：立即写入 `invalidated.json` 永久标记该包失效并拒绝返回，要求重新发包（开放模式若同一会话提交不同 `plan_hash` 亦直接拒绝）。
- **只读离线审计**：运行下列命令核对已发包账本及可选 WorkBuddy 会话日志，严禁为查记录执行 `ticket`：

```sh
MOCK_MODE=true python -m workbuddy.audit_sessions \
  --index workspace/outputs/workbuddy-r3/issued-r3b.json \
  --index workspace/outputs/workbuddy-r3/issued-remaining.json \
  --projects-dir ~/.workbuddy/projects
```

审计脚本严格跳过内部推理与凭据，按会话区分 `verified_first_run`、`untriggered_builtin_agent`、`call_failed`、`cross_session_reused`、`invalidated` 与 `duplicate_computation`（如取得回执后又调内置表格代理重算）。若发现历史答案泄漏，排除整轮；缺失 run 或无法核对的证据不得记作成功调用；不要把模型选用其他工具的结果当作禁用组。

隔离范围是本地取证入口及其统计子进程。WorkBuddy 自己的终端、文件和记忆权限独立于数证；能在同一用户权限下访问其他文件的宿主仍可能自行搜索或复算，不能将本措施当作系统沙箱。
