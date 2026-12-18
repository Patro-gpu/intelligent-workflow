---
name: shuzheng-claim-planner
description: >-
  命题冻结与双轮增量验证规划 Skill（/challenge）：仅凭单个 CSV/XLSX 数据文件与一句业务声明，
  即可将自然语言结论冻结为严格 ClaimSpec，输出初审与反方双视角争议清单及去重后的白名单 MCP 验证计划。
  当用户需要对一条数据结论做命题拆解、反方质疑或设计统计核验计划（/challenge / claim planner）时使用；
  不要用于纯概念问答、直接执行统计计算或输出最终 verified/contradicted 裁决。
license: MIT
compatibility: >-
  Python >=3.11 (offline mock mode compatible with >=3.9); requires pydantic>=2.0, pandas>=2.0,
  numpy>=1.24, pyyaml>=6.0; optional openai>=1.30 (only needed for --live mode with DEEPSEEK/DOUBAO/QWEN API keys).
metadata:
  author: "Shuzheng Audit Team"
  version: "1.0.0"
  command: "/challenge"
  offline_ready: "true"
  requires_api_key: "false"
---

# Skill 3: 命题冻结与双轮增量验证规划（`shuzheng-claim-planner` / `/challenge`）

> **离线可用声明**：默认运行于 `MOCK_MODE` 离线模式，**无需任何 API Key 即可独立完成命题冻结、反方质疑与白名单验证规划**；仅显式传入 `--live` 时调用外部模型。

## 1. 适用范围与职责边界

- **适用场景**：给定 `.csv` / `.xlsx` 表格与一句业务结论，识别命题类型（`descriptive | direction | magnitude | universal | causal`），拆解最多 1 主 + 2 子命题，输出反方质疑清单与去重后的白名单验证任务。
- **不做什么**：仅行使**辩论与规划权**，不直接执行任意代码，绝不越权输出最终 `verified / contradicted` 裁决。

## 2. 跨平台可执行命令（兼容 Windows / macOS / Linux）

安装项目后（`pip install -e .`）可在**任意工作目录**直接调用：

```bash
# 1. 离线默认模式（无需 API Key）
shuzheng-challenge challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"

# 2. 附带业务背景识别缺失混淆字段缺口
shuzheng-challenge challenge --data data/fixtures/case_05_missing_confounder.csv --claim "发放消费券使商户订单增加了 48 单。" --context "同期存在平台大促活动，但本表未提供大促标记列"

# 3. 支持直接读取 Excel (.xlsx)（也支持 python -m skills.skill_3_claim_planner.cli）
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet "Monthly_Ops" --claim "发放门店优惠券使月均订单增加了 60 单。"
```

## 3. 输入 / 输出契约与安全权限边界

- **输入**：`--data <.csv/.xlsx 路径>`、`--claim <业务结论>`、可选 `--sheet <工作表名>`、`--context <业务背景>`、`--live`（默认关闭）。
- **输出**：标准 JSON，包含 `claim_spec`（`ClaimSpec`）、`challenger_objections`（结构化反方质疑）、`planned_tasks`（`request_key` 去重且白名单过滤后的 `VerificationTask`）及 `model_diversity_lost`。
- **安全边界**：仅向规划层暴露脱敏 `DatasetProfile`（`col_01..`），不透传原始表头与明细行；非白名单工具请求自动拒绝入队；第 2 轮增量仅接受 5 种 `ReviewAction` 枚举，拦截复读。

## 4. 最小可运行示例

在仓库根目录运行 `shuzheng-challenge`，按顺序传入 [input.json](examples/input.json) 中的参数。示例复用仓库内 20 行合成数据，[output.json](examples/output.json) 摘录可核对的输出字段。

- **正向规划**：`case_03_promo_confounding.csv` 识别 `claim_type="causal"`，规划 `group_compare`（总体 + 按 `col_03` 分层）与 `sensitivity_check`（`winsorize_5pct`）。
- **缺口识别**：`case_05_missing_confounder.csv` 配合 `--context` 自动标记 `issue_type="missing_field"` 且 `status="unresolvable"`，防止下游误判 `verified`。

## 宿主模型协作（V3 试验接口）

宿主可在本地读取 /inspect 的 profile，提出列绑定。只把数据集哈希、原句和列 ID 作为 JSON 传给主工作流的 `audit --host-plan`。跨期比较使用 `base_col_id`、`current_col_id`，二组平均订单量比较使用 `group_col_id`、`target_col_id`。不得提交裁决、工具或证据。使用 `--json-verdict` 获取本地核验结果。独立 /challenge 仍只做规划。详见仓库 docs/V3_HANDOFF.md。
