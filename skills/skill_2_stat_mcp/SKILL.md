---
name: shuzheng-stat-mcp
description: 白名单受控统计取证 Skill 与标准 stdio MCP Server（/verify）：严禁 eval/exec/query，仅暴露 5 个纯确定性统计工具（inspect_data、aggregate、group_compare、sensitivity_check、get_evidence），输出带 SHA-256 去重键与唯一 evidence_id 的可追溯证据账本。
triggers:
  - "/verify"
  - "统计复算"
  - "分层检验"
  - "辛普森悖论复核"
  - "缩尾敏感性检验"
  - "stat mcp"
runtime:
  python: ">=3.11 (CLI offline compatible with >=3.9; FastMCP stdio server requires >=3.10 + mcp>=1.0)"
  dependencies:
    - pydantic>=2.0
    - pandas>=2.0
    - numpy>=1.24
    - scipy>=1.11
    - pyyaml>=6.0
    - mcp>=1.0 (for stdio MCP server)
  env_vars: []
  offline_ready: true
  requires_api_key: false
---

# Skill 2: 白名单受控统计 MCP（`shuzheng-stat-mcp` / `/verify`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**。

## 1. 独立应用场景与职责边界

面向数字经济实证复核、商业指标审计与教学实验验证，解决“让大模型手算出错”或“开放 Python 沙箱执行任意代码存在安全风险”的两难问题：
- **适用场景**：对业务数据执行聚合核验（均值/中位数/总和/计数/比率）、两组均值差及 Welch t 检验、按混淆变量分层复算（排查辛普森悖论）、以及 5% 缩尾 / 去 1% 极值 / 中位数对比 / IQR 去极值稳健性检验。
- **职责边界**：仅行使**取证权**，提供纯确定性 Python 统计计算与不可篡改证据账本（`evidence_ledger.jsonl`），**不负责提出业务假设，也不做最终裁决**。

## 2. 跨平台可执行命令模板

以下命令同时兼容 **Windows（PowerShell / CMD）** 与 **macOS / Linux**，请在仓库根目录执行：

```bash
# 1. 分层组间比较（排查辛普森悖论）
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03

# 2. 异常值敏感性检验（5% 缩尾）
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_04_outlier_sensitivity.csv --tool sensitivity_check --target-col col_03 --group-col col_02 --method winsorize_5pct

# 3. 聚合指标复算
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_02_denominator_error.csv --tool aggregate --target-col col_02 --metric sum

# 4. 启动标准 stdio MCP Server（供 OpenClaw / WorkBuddy 挂载）
python -m skills.skill_2_stat_mcp.server
```

## 3. 输入 / 输出契约与安全权限边界

- **5 个白名单工具**：
  1. `inspect_data(dataset_id)`
  2. `aggregate(dataset_id, target_col_id, metric, filters=None)`（`metric` 枚举：`mean | median | sum | count | rate`）
  3. `group_compare(dataset_id, target_col_id, group_col_id, metric="mean", stratify_col_id=None)`（`metric` 枚举：`mean | median`）
  4. `sensitivity_check(dataset_id, target_col_id, group_col_id, method="winsorize_5pct")`（`method` 枚举：`winsorize_5pct | trim_top_1pct | median_vs_mean | drop_outliers_iqr`）
  5. `get_evidence(run_id, evidence_id=None)`
- **输出**：冻结契约 `EvidenceRecord` JSON，包含唯一 `evidence_id`、`dataset_hash`、`request_hash`、`result_hash`、`sample_size`、`result` 与 `limitations`；缺失统计量严格返回 `null`。
- **安全边界**：
  - 严禁 `eval` / `exec` / `DataFrame.query` / SQL 拼接；
  - 仅接受已登记 `dataset_id`、安全列 ID（`col_01..`）及白名单枚举参数；
  - 同 `(dataset_hash, tool_id, tool_version, parameters)` 自动命中 `request_key` 去重缓存，避免重复计算；
  - 证据账本仅写入受控输出目录 `workspace/outputs/<run_id>/evidence_ledger.jsonl`。

## 4. 最小可运行示例

### 示例 A（正向复算与辛普森悖论揭露）
```bash
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03
```
预期输出要点：总体 `diff` 为 `48.0`，按 `col_03`（`is_promo`）分层后 `strata` 中大促组与非大促组差值均严格为 `0.0`，生成唯一 `ev_...` 证据 ID。

### 示例 B（异常 / 反证示例：头部极值衰减与非法参数拦截）
```bash
# 极值敏感性：5% 缩尾后均值差从 48 衰减超 50%
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_04_outlier_sensitivity.csv --tool sensitivity_check --target-col col_03 --group-col col_02 --method winsorize_5pct

# 非法列名或非白名单枚举会被直接拒绝（返回非零退出码）
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool aggregate --target-col col_99 --metric sum
```
预期输出要点：前者返回 `relative_change_ratio > 0.5` 并附带局限提示；后者因 `col_99` 未在安全列映射表中登记，抛出 `SecurityError` 拦截。
