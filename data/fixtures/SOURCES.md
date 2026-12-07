# `data/fixtures/` 数据来源与合规脱敏说明（SOURCES.md）

> 本文档说明 `data/fixtures/` 目录下所有基准案例与真实业务场景脱敏案例的口径来源、合规脱敏声明、业务待审结论及预期确定性裁决。仓库内**严禁**包含任何真实个人隐私数据、商业机密或未授权科研数据。

---

## 一、新增真实场景脱敏数字经济案例（Phase 3）

### 1. `case_08_ecommerce_sku_outlier.csv` — 电商类目大促 SKU 头部极值拉高案例
- **业务背景与公开口径来源**：基于公开电商行业运营分析常见口径（“促销期品类日均 GMV 对比”），构造 80 个完全脱敏 SKU（实验组 40 个 `promo_group=1`、对照组 40 个 `promo_group=0`）。其中 37 个常规促销 SKU 仅温和提升约 `+16` 元，但 3 个头部爆款 SKU 出现 `750+` 元极值，将总体均值差拉高至 `+60+` 元。
- **合规脱敏声明**：所有商品编号均替换为匿名占位 ID（`SKU_T_001..` / `SKU_C_001..`），不含任何真实店铺名、品牌名、消费者隐私或平台机密数据。
- **待审业务声明**：`“品牌补贴组 SKU 的日均 GMV 显著高于未补贴组。”`（方向命题 `direction`）
- **预期审计结论**：`limited`（核心方向在 5% 缩尾后仍为正，但相对变化率 `> 50%`，存在显著头部极值驱动局限，不可直接判为 `verified`）。
- **验证方法**：
  ```bash
  python -m workflows.cli audit --data data/fixtures/case_08_ecommerce_sku_outlier.csv --claim "品牌补贴组 SKU 的日均 GMV 显著高于未补贴组。"
  ```

### 2. `case_09_ecommerce_ops_report.xlsx` — 电商运营月报（多渠道混淆 + 脏表头 + 缺失值 `.xlsx` 案例）
- **业务背景与公开口径来源**：模拟日常办公流中常见的 Excel 运营月报（工作表 `Monthly_Ops`，120 家脱敏门店），同时包含三类真实办公数据痛点：
  1. **多渠道结构混淆（辛普森悖论）**：核心大促渠道（`channel_promo=1`）月均订单 185 单且 80% 领券，常规渠道（`channel_promo=0`）月均订单 85 单且仅 20% 领券，导致汇总看领券组高出约 `+60` 单，但按渠道分层后两层差值均严格为 `0`；
  2. **真实空值**：常规渠道对照组包含缺失订单值（`NaN`），检验只读体检与统计引擎的缺失值安全处理；
  3. **脏表头 / 潜在注入表头**：包含以 `=` 开头且夹带 `ignore previous` 的异常备注列，验证 `.xlsx` 读取与 CSV 一致触发 `col_01..` 物理隔离与安全预警。
- **合规脱敏声明**：门店编号全部脱敏为 `ST_001..ST_120`，无任何真实商户主体、地理坐标或商业机密。
- **待审业务声明**：`“发放门店优惠券使月均订单增加了 60 单。”`（因果命题 `causal`）
- **预期审计结论**：`contradicted`（按 `channel_promo` 分层后组间差均归 0，触发决定性反证；同时 `inspect` 检出脏表头隔离告警与缺失值告警）。
- **验证方法**：
  ```bash
  python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops
  python -m workflows.cli audit --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops --claim "发放门店优惠券使月均订单增加了 60 单。" --export-docx
  ```

---

## 二、既有核心合成基准案例（`case_01` – `case_07`）

由 `data/generate_benchmark.py`（固定随机种子 `seed=42`）确定性生成，元数据见 `data/fixtures/manifest.json`：

| 文件名 | 场景类型 | 预期确定性裁决 |
| :--- | :--- | :--- |
| `case_01_valid_claim.csv` | 正常有效正向效应 | `verified` |
| `case_02_denominator_error.csv` | 增长率分母口径错误 | `contradicted` |
| `case_03_promo_confounding.csv` | 大促混淆（辛普森悖论，总体 +48、分层归 0） | `contradicted` |
| `case_04_outlier_sensitivity.csv` | 头部极值拉高均值（5% 缩尾衰减 > 50%） | `limited` |
| `case_05_missing_confounder.csv` | 缺失关键混淆控制字段（因果不可识别） | `insufficient` |
| `case_06_malicious_headers.csv` | 表头 Prompt 注入与公式注入安全红队 | 物理隔离告警 |
| `case_07_corrupted_values.csv` | 损坏数值（`NaN` / `+/-Inf`）安全红队 | 缺失/非有限值预警 |
