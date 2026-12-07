---
name: shuzheng-data-profiler
description: 只读安全数据体检 Skill（/inspect）：在沙箱路径校验下加载 CSV/XLSX 表格，完成 col_01.. 安全列 ID 映射、缺失率/分位数/重复行/IQR 极值体检，并隔离恶意提示词表头与公式注入单元格。
triggers:
  - "/inspect"
  - "数据体检"
  - "表头安全隔离"
  - "缺失值与极值扫描"
  - "data profile"
runtime:
  python: ">=3.11 (core offline compatible with >=3.9)"
  dependencies:
    - pydantic>=2.0
    - pandas>=2.0
    - numpy>=1.24
    - pyyaml>=6.0
    - openpyxl>=3.1 (optional; built-in stdlib fallback included)
  env_vars: []
  offline_ready: true
  requires_api_key: false
---

# Skill 1: 数据质量与语义体检（`shuzheng-data-profiler` / `/inspect`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**。

## 1. 独立应用场景与职责边界

面向数字经济课程研究、商业运营复盘与科研实证分析的数据前置体检环节，解决“直接把原始表格喂给大模型导致表头 Prompt 注入、盲目算均值掩盖极值/缺失/空值”的真实痛点：
- **适用场景**：拿到一份运营月报、电商订单表、消费券实验表（`.csv` 或 `.xlsx`）后，快速盘点行列规模、字段类型、候选分组/分层列、缺失率、分位数、重复行及 IQR 极值数量。
- **职责边界**：仅负责只读数据体检与脱敏画像（`DatasetProfile` + `summary`），**不做统计检验、不做业务结论裁决、不修改原始文件**。

## 2. 跨平台可执行命令模板

以下命令同时兼容 **Windows（PowerShell / CMD）** 与 **macOS / Linux**，请在仓库根目录下运行（严禁使用硬编码本机绝对路径）：

```bash
# 基础 CSV 体检
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv

# 指定显式 dataset_id
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_04_outlier_sensitivity.csv --dataset-id ds_outlier_demo

# 读取 Excel (.xlsx) 指定工作表（默认首个工作表）
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet "Monthly_Ops"
```

## 3. 输入 / 输出契约与安全权限边界

- **输入**：`--data <相对或允许根目录内路径>`（支持 `.csv` / `.xlsx`）、可选 `--sheet <工作表名>`、可选 `--dataset-id <标识>`。
- **输出**：标准 JSON，包含：
  - `profile`：冻结契约 `DatasetProfile`（`dataset_id`、`dataset_hash`、`row_count`、`col_count`、`columns` 含 `col_01..` 与 `raw_name_hash`、`quality_warnings`、`candidate_group_cols`）；
  - `summary`：脱敏列级统计摘要（`duplicate_rows`、各列 `missing_count`、`missing_rate`、`nunique`、`quantiles`、`iqr_outlier_count`）。
- **安全边界**：
  - 仅允许只读访问 `configs/mcp_servers.yaml` 中白名单根目录（`data/fixtures`、`data/fixtures_full`、`workspace/inputs`），强制 `.resolve()` 拦截 `../` 路径穿越与符号链接逃逸；
  - 默认硬上限：单文件 `<= 10 MB`、`<= 100,000` 行、`<= 100` 列；
  - 所有原始列名映射为 `col_01, col_02, ...`，可疑 Prompt 注入表头与公式前缀单元格触发 `quality_warnings` 并物理隔离；
  - 纯本地执行，无任何外部数据上传。

## 4. 最小可运行示例

### 示例 A（正向体检：识别混淆分层候选列与分位数）
```bash
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv
```
预期输出要点：`row_count` 为 `200`，`candidate_group_cols` 包含发券列与大促分层列（`col_02`, `col_03`），数值列返回完整 `p25/p50/p75` 分位数与 `iqr_outlier_count`。

### 示例 B（异常 / 安全隔离示例：拦截恶意提示词表头与损坏数值）
```bash
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_06_malicious_headers.csv
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_07_corrupted_values.csv
```
预期输出要点：`case_06` 将恶意表头隔离为 `col_01..` 并在 `quality_warnings` 中标记 `suspicious header isolated`；`case_07` 显式检出 `NaN` 与 `+/-Inf` 非有限值预警；若传入越权路径（如 `../../etc/passwd` 或 `../.env`）则直接抛出 `SecurityError` 拒绝读取。
