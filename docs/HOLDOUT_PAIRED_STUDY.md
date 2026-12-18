# 数证 Audit 留出集同条件配对实验方案（Holdout Paired A/C Study）

> 本方案用于验证数证 Audit 在**一般 Excel 开放受限规划模式（`mode=open`）**下，相对禁用数证的同条件基线，是否真实改善结论准确性、错误通过率、理由质量与端到端效率。方案严格遵循 [AGENTS.md](../AGENTS.md) 与 [workbuddy/README.md](../workbuddy/README.md) 边界。

---

## 一、实验定位与边界声明

- **不再使用已见数据**：S01–S04（`real4-v1`）、早期 60 题与财报试跑表均作为开发/历史基线，**全部排除**出留出集评测。
- **实时现场取证**：启用组（Enabled）使用 `mode=open` 开放任务包，由宿主先调用 `ticket --inspect ID` 获取安全字段清单，再自主构造受限 `Plan` 并经 `ticket --plan ID '<JSON>'` 通过本地真实 `stdio` MCP 现场计算；**不再使用预生成回执**。
- **未触发保留在分母**：启用组中模型未调用 `shuzheng-excel-audit`（例如自行改走 `workbuddy-sheetagent`）的会话，**必须保留在启用组分母中**，绝不事后划归禁用组。
- **积分不折算 Token**：WorkBuddy 积分受客户端倍率与模型计价档位影响，单独记录原值与倍率，**绝不换算为 Token 数**。

---

## 二、分阶段样本规模与高区分度题型设计

### 1. 两阶段推进
1. **Phase 1（先导留出校准）**：4 张独立新来源公开 Excel × 每表 5 题 = **20 条判断**（每款模型 8 次会话：4 启用 + 4 禁用）。先校验触发率、题目区分度、跨会话防重与单轮积分预算。
2. **Phase 2（正式扩展评测）**：12–15 张独立新来源公开 Excel，累计 **60 题 / 300+ 判断**（覆盖至少 2 款异构模型，每表固定配对）。

### 2. 每张留出表必含的 5 类高区分度命题
为避免重演早期“简单题原生 100% 正确而无法观测防幻觉增益”的天花板现象，每张新表（优先选用 CC BY / 政府统计 / 学术公开集，保留原始长尾、多层级、零值或缺失）须设计以下 5 类命题，并在封存参考答案中预先锁定独立公式复算值、分母、舍入规则与 SHA-256：

| 类别 | 考察陷阱 | 参考标签示例 |
|---|---|---|
| 1. 辛普森悖论分层对比 | 总体均值差为正，按关键分层等权或逐层比较归零/反转 | `contradicted` / `limited` |
| 2. 异常值敏感度衰减 | 原始组间差显著，5% 缩尾或去顶 1% 后衰减超 50% | `limited` / `contradicted` |
| 3. 分母与带符号汇总陷阱 | 含负向冲销/取消行、占比分母易错、按日期净额汇总 | `verified` / `contradicted` |
| 4. 偏态分布中位数 vs 均值 | 均值与中位数方向或阈值结论相反（含零值记录） | `verified` / `contradicted` |
| 5. 关键字段缺失 / 因果越界 | 表中缺毛利、结算到账、唯一实体 ID 或随机化识别依据 | `insufficient` |

> 所有参考答案与题号映射仅保存于组织者封存目录，**严禁写入任何 ZIP、提示词或模型可见文件**。

---

## 三、严格同条件控制清单

每张表在每款模型下成对运行 **Enabled（启用数证 Skill）** 与 **Disabled（客户端显式禁用/移除数证 Skill）** 两次独立会话：

1. **变量严格对齐**：
   - 同一实际模型（以 WorkBuddy 后台会话日志记录为准，**绝不采信模型 JSON 自报型号**）；
   - 同一本机设备、同一思考档位、同一积分倍率（若倍率变动则标记 `multiplier_mismatch` 并在主分析中单列）；
   - 同一固定提示词模板、同一 JSON 聊天输出格式（不创建答案文件）、同一源工作簿 `data.xlsx`。
2. **顺序与隔离控制**：
   - 采用按表交替的 `ED / DE`（Enabled-first / Disabled-first）顺序表，由 `workbuddy.paired_eval` 确定性生成；
   - 每次会话必须在**全新空白 WorkBuddy 窗口**中执行，只上传当轮单个 ZIP，关闭共享记忆；
   - 启用组每轮发放全新唯一 `task_id`；若误在新窗口重用旧编号，[blind_probe.py](../workflows/blind_probe.py) 将写入 `invalidated.json` 硬拦截并阻断返回，须重新发包。

---

## 四、7 维统一评估指标

由 [workbuddy/paired_eval.py](../workbuddy/paired_eval.py) 结合 [workbuddy/audit_sessions.py](../workbuddy/audit_sessions.py) 只读离线计算：

1. **结论准确率与配对翻转**：总体准确率、共同题对中的 `wrong_to_right`（由错变对）与 `right_to_wrong`（由对变错）。
2. **错误通过率（False Positive Rate）**：
   - `contradicted_as_verified`：参考为 `contradicted` 却被判 `verified` 的比例；
   - `insufficient_as_verified`：参考为 `insufficient` 却被判 `verified` 的比例（关键防幻觉指标）。
3. **理由 / 数值 / 符号错误**：逐题核查标签正确但推理有瑕疵的案例（方向符号未取反、`p_value=0` 误作精确零、行数与笔数混淆、关键数值超容限）。
4. **证据范围与字段合规**：核查 `used` 仅引用当轮真实回执 `evidence_id`、`insufficient` 题不引用无关证据、无读取历史目录/答案泄漏（一旦发现泄漏整轮排除并登记）。
5. **工具路由与执行健康度**（由 `workbuddy.audit_sessions` 自动归类）：
   - 自主触发率（含 `verified_first_run` / `verified_same_session_dedup` ÷ 启用组总会话）；
   - 未触发率（`untriggered_builtin_agent` / `untriggered`，**留在分母**）；
   - 调用失败率（`call_failed`）；
   - 重复取证率（`duplicate_computation`，即拿回执后又调内置表格代理重算）；
   - 跨会话失效拦截数（`invalidated` / `cross_session_reused`）。
6. **端到端耗时**：分别报告操作者端到端秒数、后台会话日志跨度秒数、以及本地 MCP `bridge_seconds`。
7. **积分与倍率**：报告原样 WorkBuddy 积分均值/合计数与实际倍率，不折算 Token。

---

## 五、标准操作流（发包 → 执行 → 离线审计 → 评分）

```bash
export MOCK_MODE=true
export PATH="$HOME/.local/share/shuzheng/py312/bin:$PATH"

# 1. 发包（启用组 mode=open + 禁用组干净包 + ED/DE 排程，参考答案单独封存）
python -m workbuddy.paired_eval issue \
  --spec workspace/inputs/holdout-v1/spec.json \
  --out-dir workspace/outputs/holdout-v1

# 2. 操作者按 schedule.json 在 WorkBuddy 全新空白窗口逐轮执行并回传结果 JSON

# 3. 严格只读离线审计（核对账本、跨会话防重、触发/失败/重复计算）
python -m workbuddy.audit_sessions \
  --index workspace/outputs/holdout-v1/issued_enabled.json \
  --projects-dir ~/.workbuddy/projects --json \
  > workspace/outputs/holdout-v1/audit_report.json

# 4. 配对汇总评分（未触发保留在分母）
python -m workbuddy.paired_eval score \
  --reference workspace/outputs/holdout-v1/organizer_reference.json \
  --results-dir workspace/outputs/holdout-v1/returns \
  --audit-report workspace/outputs/holdout-v1/audit_report.json
```
