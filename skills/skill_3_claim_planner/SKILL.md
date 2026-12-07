---
name: shuzheng-claim-planner
description: 命题冻结与双轮增量验证规划 Skill（/challenge）：仅凭单个数据文件与一句中文业务声明，即可将自然语言结论冻结为严格 ClaimSpec，输出初审与反方双视角争议清单及去重后的白名单 MCP 验证计划。
triggers:
  - "/challenge"
  - "反方质疑"
  - "命题冻结"
  - "设计验证计划"
  - "claim planner"
runtime:
  python: ">=3.11 (offline mock mode compatible with >=3.9)"
  dependencies:
    - pydantic>=2.0
    - pandas>=2.0
    - numpy>=1.24
    - pyyaml>=6.0
    - openai>=1.30 (only needed for --live mode)
  env_vars:
    - "可选（仅 --live 模式）：DEEPSEEK_API_KEY, DOUBAO_API_KEY, QWEN_API_KEY"
  offline_ready: true
  requires_api_key: false
---

# Skill 3: 命题冻结与双轮增量验证规划（`shuzheng-claim-planner` / `/challenge`）

> **离线可用声明**：默认运行于 `MOCK_MODE` 离线模式，**无需任何 API Key 即可独立完成命题冻结、反方质疑与白名单验证任务规划**；仅在显式传入 `--live` 时调用外部大模型 API。

## 1. 独立应用场景与职责边界

面向商业数据分析评审、论文实证开题与运营复盘前的“预审质疑”环节，帮助用户在动手跑复杂统计前，先把含糊的中文业务结论拆解为可证伪的命题，并系统列出潜在混淆因素、极值风险与口径缺口：
- **适用场景**：给定一份 `.csv` / `.xlsx` 数据表和一句中文业务结论（如“发放消费券使商户订单增加了 48 单”），自动识别命题类型（`descriptive` / `direction` / `magnitude` / `universal` / `causal`），最多拆解为 1 主 + 2 子命题，并输出去重后的白名单检验任务清单与反方质疑点。
- **职责边界**：仅行使**辩论与规划权**，绝不直接执行任意代码，也绝不越权输出最终 `verified / contradicted` 裁决。

## 2. 跨平台可执行命令模板

以下命令同时兼容 **Windows（PowerShell / CMD）** 与 **macOS / Linux**，请在仓库根目录执行：

```bash
# 离线默认模式（无需 API Key）
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"

# 附带业务背景说明（用于识别缺失混淆字段缺口）
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_05_missing_confounder.csv --claim "发放消费券使商户订单增加了 48 单。" --context "同期存在平台大促活动，但本表未提供大促标记列"

# 支持直接读取 Excel (.xlsx)
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_09_ecommerce_ops_report.xlsx --claim "平台大促活动使各渠道转化率均显著提升。"
```

## 3. 输入 / 输出契约与安全权限边界

- **输入**：`--data <数据文件路径>`（`.csv` / `.xlsx`）、`--claim <中文或英文业务结论>`、可选 `--sheet <工作表名>`、`--context <业务背景>`、`--live`（默认关闭）。
- **输出**：标准 JSON，包含：
  - `claim_spec`：冻结契约 `ClaimSpec`（`claim_type`、`metric`、`direction`、`target_value`、`unit`、`sub_claims <= 2`）；
  - `challenger_objections`：反方结构化质疑清单（`issue_id`、`issue_type`、`status`、`rationale`、`requested_test`）；
  - `planned_tasks`：基于 `request_key` 去重且经白名单过滤后的 `VerificationTask` 列表；
  - `model_diversity_lost`：异构模型降级状态标记。
- **安全边界**：
  - 内部只读读取数据并仅向规划层暴露脱敏 `DatasetProfile`（`col_01..`），不透传原始表头与原始明细行；
  - 所有建议任务严格过滤至 5 个白名单统计工具，非白名单工具请求会被自动拒绝入队；
  - 第 2 轮增量规划仅接受 5 种 `ReviewAction` 枚举，拦截复读与无证据妥协。

## 4. 最小可运行示例

### 示例 A（正向规划：识别混淆分层与缩尾敏感性双检验）
```bash
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"
```
预期输出要点：`claim_spec.claim_type` 识别为 `causal`，`planned_tasks` 自动规划 `group_compare`（总体 + 按 `col_03` 分层）与 `sensitivity_check`（`winsorize_5pct`），且 `skipped_duplicate_tasks` 统计重复去重次数。

### 示例 B（异常 / 缺口示例：识别缺失混淆控制字段）
```bash
python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_05_missing_confounder.csv --claim "发放消费券使商户订单增加了 48 单。" --context "数据缺少同期大促标记"
```
预期输出要点：`challenger_objections` 中自动标记 `issue_type: "missing_field"` 且 `status: "unresolvable"`，提示无法识别因果净效应，防止下游误判为 `verified`。
