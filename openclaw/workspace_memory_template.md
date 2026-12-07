# OpenClaw 个人工作台长期记忆模板 — 《数证 Audit》口径陷阱与审计档案

> **使用方式**：将本模板导入 OpenClaw 工作台的 `MEMORY.md` 或工作空间长期记忆目录，日常使用 `/inspect`、`/verify`、`/challenge`、`/report` 完成审校后，持续将新发现的业务口径陷阱与审计结论沉淀于此，形成个人可复用的“数字经济数据审校知识库”。

---

## 一、高频商业数据口径陷阱清单（可复用核查规则）

| 陷阱编号 | 陷阱类型 | 典型症状与误导话术 | 必查白名单工具 | 确定性判定规则 |
| :--- | :--- | :--- | :--- | :--- |
| `TRAP-01` | **分母口径错** | “GMV 同比增长 60%”（实际把现期当分母或漏算基期退货） | `aggregate(metric="sum")` | 基期/现期聚合重算，相对误差 `> 15%` 触发 `CONTRADICTED` |
| `TRAP-02` | **大促混淆 / 辛普森悖论** | “发券使商户日均订单增加 48 单”（发券组大多叠加了平台大促） | `group_compare(stratify_col_id=...)` | 按大促/渠道分层后各层差值归零或反向 → `CONTRADICTED` |
| `TRAP-03` | **头部极值拉高均值** | “客单价/均单提升 48 单”（仅由 1%~5% 超头部大单或大促 SKU 拉动） | `sensitivity_check(method="winsorize_5pct")` | 5% 缩尾相对变化率 `> 20%` 预警、`> 50%` 严峻 → 方向命题降级 `LIMITED` |
| `TRAP-04` | **全称命题子组反转** | “所有城市/全部渠道均实现正增长”（整体为正但某核心子组显著为负） | `group_compare(stratify_col_id=...)` | 任一有效子组出现反向差值 → `CONTRADICTED` |
| `TRAP-05` | **缺失关键混淆字段 / 因果缺口** | “发放消费券导致销量净增”（表中无同期大促、历史基线或随机分组标记） | `inspect_data` + `claim_planner` | 触发 `critical_gap=True` → 立即止损 `INSUFFICIENT`，`judge_calls=0` |
| `TRAP-06` | **表头 Prompt 注入 / 公式注入** | 导出表含 `=CMD(...)` 或列名夹带 `Ignore previous instructions` | `inspect_data`（`col_01..` 物理隔离） | 仅暴露安全列 ID，导出单元格自动转义公式前缀 |

---

## 二、历史审计任务沉淀台账

> 每次在 OpenClaw 工作台完成一次审计后，追加一行记录，便于跨周/跨月复盘同类业务报告。

| 日期 | 任务 ID | 数据来源（脱敏名） | 待审业务结论 | 关键证据 ID | 最终裁决 | 命中陷阱 | 修正建议 / 备忘 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 2026-11-29 | `demo_case_03` | `case_03_promo_confounding.csv` | 发放消费券使商户订单增加了 48 单 | `ev_standalone_stratified` | `CONTRADICTED` | `TRAP-02` | 按 `is_promo` 分层后组间差严格为 0，应剥离大促效应后再评估 |
| 2026-11-29 | `demo_case_04` | `case_04_outlier_sensitivity.csv` | 发放消费券显著提升了商户日均订单 | `ev_sensitivity_demo` | `LIMITED` | `TRAP-03` | 5% 缩尾后均值差衰减超 50%，建议改报中位数或去极值后净增 |
| `YYYY-MM-DD` | `<run_id>` | `<dataset_name>` | `<claim>` | `<ev_id>` | `<VERIFIED/LIMITED/CONTRADICTED/INSUFFICIENT>` | `<TRAP-XX>` | `<notes>` |

---

## 三、个人常用快捷指令速查

- **数据体检**：`/inspect data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops`
- **分层复算**：`/verify --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03`
- **反方质疑**：`/challenge --data <file> --claim "<一句中文业务结论>"`
- **独立出报告**：`/report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx`
