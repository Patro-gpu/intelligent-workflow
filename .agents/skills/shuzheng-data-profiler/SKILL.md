---
name: shuzheng-data-profiler
description: >-
  只读安全数据体检 Skill（/inspect）：在沙箱路径校验下加载 CSV 或 Excel (.xlsx) 表格，
  完成 col_01.. 安全列 ID 映射、缺失率/分位数/重复行/IQR 极值体检，并隔离恶意提示词表头与公式注入单元格。
  当用户要求对 CSV/XLSX 数据表做质量体检、表头安全隔离、缺失值或极值扫描（data profile / /inspect）时使用；
  不要用于一般概念问答、统计显著性检验或业务结论最终裁决。
license: MIT
compatibility: >-
  Python >=3.11 (offline CLI compatible with >=3.9); requires pydantic>=2.0, pandas>=2.0,
  numpy>=1.24, pyyaml>=6.0; optional openpyxl>=3.1 (built-in stdlib OOXML fallback included).
metadata:
  author: "Shuzheng Audit Team (钟国铭)"
  version: "1.0.0"
  command: "/inspect"
  offline_ready: "true"
  requires_api_key: "false"
---

# Skill 1: 数据质量与语义体检（`shuzheng-data-profiler` / `/inspect`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**。

## 1. 适用范围与职责边界

- **适用场景**：拿到运营月报、电商订单表、消费券实验表（`.csv` / `.xlsx`）后，快速盘点行列规模、字段类型、候选分组/分层列、缺失率、分位数、重复行及 IQR 极值数量，并隔离恶意表头。
- **不做什么**：不做假设检验或因果推断、不做最终业务结论裁决、不修改原始数据文件。

## 2. 跨平台可执行命令（兼容 Windows / macOS / Linux）

安装项目后（`pip install -e .`）可在**任意工作目录**直接调用，也支持在仓库根目录使用 `python -m`：

```bash
# 方式 A：安装后跨目录直接调用（推荐）
shuzheng-inspect inspect --data data/fixtures/case_03_promo_confounding.csv
shuzheng-inspect inspect --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet "Monthly_Ops"

# 方式 B：仓库根目录模块调用
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_04_outlier_sensitivity.csv --dataset-id ds_outlier_demo
```

## 3. 输入 / 输出契约与安全权限边界

- **输入**：`--data <允许根目录内的 .csv 或 .xlsx 路径>`、可选 `--sheet <工作表名>`、可选 `--dataset-id <标识>`。
- **输出**：标准 JSON，包含冻结契约 `profile`（`DatasetProfile`，含 `col_01..` 安全列映射、`raw_name_hash`、`quality_warnings`、`candidate_group_cols`）与脱敏列级统计 `summary`（`duplicate_rows`、`missing_rate`、`quantiles`、`iqr_outlier_count`）。
- **安全边界**：
  - 仅允许只读访问 `configs/mcp_servers.yaml` 白名单根目录，强制 `.resolve()` 拦截 `../` 路径穿越与符号链接逃逸；
  - 默认上限：单文件 `<= 10 MB`、`<= 100,000` 行、`<= 100` 列；
  - 所有原始列名隔离为 `col_01..`，可疑 Prompt 注入表头与公式单元格触发预警且不执行；纯本地运行，无外部上传。

## 4. 最小可运行示例

在仓库根目录运行 `shuzheng-inspect`，按顺序传入 [input.json](examples/input.json) 中的参数。示例复用仓库内 20 行合成数据，[output.json](examples/output.json) 摘录可核对的输出字段。

- **正向体检**：`shuzheng-inspect inspect --data data/fixtures/case_03_promo_confounding.csv` → 返回 `row_count=200`、`candidate_group_cols=["col_02", "col_03"]` 及分位数摘要。
- **异常与安全隔离**：`case_06_malicious_headers.csv` 触发 `suspicious header isolated` 预警；`case_07_corrupted_values.csv` 检出 `NaN`/`+/-Inf`；越权路径（如 `../../etc/passwd`）抛出 `SecurityError`。
