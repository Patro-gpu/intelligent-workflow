---
name: shuzheng-stat-mcp
description: >-
  白名单受控统计取证 Skill 与标准 stdio MCP Server（/verify）：严禁 eval/exec/query，
  仅暴露 5 个纯确定性统计工具（inspect_data、aggregate、group_compare、sensitivity_check、get_evidence），
  输出带 SHA-256 去重键与唯一 evidence_id 的可追溯证据账本。
  当用户需要对数据表执行统计复算、分层检验（排查辛普森悖论）、缩尾/去极值敏感性检验或启动统计 MCP Server（/verify / stat mcp）时使用；
  不要用于一般统计概念问答、自由 Python 代码执行或脱离数据的结论裁决。
license: MIT
compatibility: >-
  Python >=3.11 (CLI offline compatible with >=3.9; FastMCP stdio server requires >=3.10 and mcp>=1.0,<2);
  requires pydantic>=2.0, pandas>=2.0, numpy>=1.24, scipy>=1.11, pyyaml>=6.0, jsonschema>=4.20.
metadata:
  author: "Shuzheng Audit Team (刘大恺)"
  version: "1.0.0"
  command: "/verify"
  offline_ready: "true"
  requires_api_key: "false"
---

# Skill 2: 白名单受控统计 MCP（`shuzheng-stat-mcp` / `/verify`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**。

## 1. 适用范围与职责边界

- **适用场景**：对业务数据执行聚合核验（`mean | median | sum | count | rate`）、两组均值/中位数差及 Welch t 检验、按混淆变量分层复算（排查辛普森悖论）、以及 5% 缩尾 / 去 1% 极值 / 中位数对比 / IQR 去极值稳健性检验。
- **不做什么**：仅行使**取证权**，严禁任意代码执行（`eval`/`exec`/`DataFrame.query`），不提出业务假设，也不做最终裁决。

## 2. 跨平台可执行命令（兼容 Windows / macOS / Linux）

安装项目后（`pip install -e .`）可在**任意工作目录**直接调用：

```bash
# 1. 分层组间比较（排查辛普森悖论）
shuzheng-verify verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03

# 2. 异常值敏感性检验（5% 缩尾）
shuzheng-verify verify --data data/fixtures/case_04_outlier_sensitivity.csv --tool sensitivity_check --target-col col_03 --group-col col_02 --method winsorize_5pct

# 3. 聚合指标复算（也支持 python -m skills.skill_2_stat_mcp.cli）
python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_02_denominator_error.csv --tool aggregate --target-col col_02 --metric sum

# 4. 启动标准 stdio MCP Server（供 OpenClaw / WorkBuddy 挂载）
python -m skills.skill_2_stat_mcp.server
```

## 3. 输入 / 输出契约与安全权限边界

- **5 个白名单工具**：`inspect_data`、`aggregate`、`group_compare`、`sensitivity_check`、`get_evidence`。
- **输出**：冻结契约 `EvidenceRecord` JSON（唯一 `evidence_id`、`dataset_hash`、`request_hash`、`result_hash`、`sample_size`、`result`、`limitations`）；缺失统计量严格返回 `null`。
- **安全边界**：仅接受已登记 `dataset_id`、安全列 ID（`col_01..`）及白名单枚举；同 `(dataset_hash, tool_id, tool_version, parameters)` 自动命中 `request_key` 去重缓存；证据账本仅写入 `workspace/outputs/<run_id>/evidence_ledger.jsonl`。

## 4. 最小可运行示例

在仓库根目录运行 `shuzheng-verify`，按顺序传入 [input.json](examples/input.json) 中的参数。示例复用仓库内 20 行合成数据，[output.json](examples/output.json) 摘录可核对的输出字段。

- **正向分层复算**：`case_03_promo_confounding.csv` 按 `col_03` 分层后总体 `diff=48.0`、两层 `strata.diff=0.0`，生成唯一 `ev_...`。
- **异常与拦截**：`case_04_outlier_sensitivity.csv` 5% 缩尾后 `relative_change_ratio > 0.5`；传入未登记列名 `--target-col col_99` 抛出 `SecurityError` 并返回非零退出码。

## 宿主按需取证

在宿主已能读表、只需补充统计核验时，可用 `python -m workflows.probe --data workspace/inputs/demo.xlsx --sheet Sheet1` 获取安全列 ID 与快照哈希。自行决定是否继续。若需复核，再附加 `--plan` 传入如下 JSON，替换为真实哈希及列 ID。

```json
{"dataset_hash":"<上一步返回的哈希>","requests":[{"tool":"inspect_data","args":{"target_col_id":"col_05","factor_col_id":"col_04","stratify_col_id":"col_01"}}]}
```

只选目标列即可检查分布。指定因子后提供相关与两组统计；再加分层列，用共同完整数值样本的全局中位数切分，等号归低组。每次限八项请求，重复参数会去重。回执不含裁决，不能据相关关系推断因果。完整审计继续走 workflows.cli。
