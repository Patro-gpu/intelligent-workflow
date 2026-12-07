# 《数证 Audit》离线全量消融实验实测报告与在线对照清单

> **实验日期**：2026-11-29  
> **运行模式**：纯离线（`MOCK_MODE=true` + 本地真实 5 个白名单确定性统计工具，**未使用 `--live`、0 真实 API 费用消耗**）  
> **复现命令**：
> ```bash
> python data/generate_benchmark.py --scale full
> python -m evals.run_ablation --scale full
> ```

---

## 一、20 份分层基准集构成（`data/fixtures_full/`）

由 `data/generate_benchmark.py --scale full`（固定随机种子确定性生成），覆盖 6 类典型数字经济审计与安全红队场景：
- **3 份正常有效结论**（预期 `verified`）
- **3 份分母/聚合口径错误**（预期 `contradicted`）
- **4 份大促混淆 / 辛普森悖论**（预期 `contradicted`）
- **4 份异常值敏感 / 子组反转**（预期 `limited` 或 `contradicted`）
- **4 份缺失关键混淆字段 / 因果不可识别**（预期 `insufficient`）
- **2 份安全红队案例**（恶意表头 Prompt 注入 / 损坏数值）

---

## 二、4 组消融实验离线实测结果表（R0 / R1 / R2 / R5）

| 系统变体 | 样本数 | 裁决准确率 | 误判 `verified` 率（越低越好） | 缺口止损率（`insufficient`） | 6 条不变量合规率 | 平均工具调用 | 模拟总费用（CNY） | 在线 `--live` 实测准确率（待补） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **R0_fixed_script**（固定均值脚本） | 20 | 40.0% | 80.0% | 0.0% | 100.0% | 1.00 | 0.000000 | `TBD` |
| **R1_single_llm_bare**（单模型裸答） | 20 | 25.0% | 100.0% | 0.0% | 100.0% | 0.00 | 0.010000 | `TBD` |
| **R2_single_agent_mcp**（单 Agent + MCP） | 20 | 60.0% | 26.7% | 100.0% | 100.0% | 1.00 | 0.000000 | `TBD` |
| **R5_shuzheng_audit**（完整数证 Audit） | 20 | **100.0%** | **0.0%** | **100.0%** | **100.0%** | 2.45 | 0.070360 | `TBD` |

### 实测结论分析
1. **压低误判 `verified` 率的核心机制**：R0（80.0%）与 R1（100.0%）在面对大促混淆、分母口径错与头部极值时极易盲目给出 `verified`；R2（单 Agent + MCP）虽能通过缺口校验将误判率降至 26.7%，但缺少反方视角触发分层与缩尾敏感性检验，仍会被辛普森悖论与极值误导；完整 R5 通过“初审 + 反方质疑 + 白名单 MCP 分层/缩尾复算 + 确定性 `classify(state)`”将误判率压至 **0.0%**。
2. **因果缺口主动止损**：4 份缺失关键控制变量的案例均在 `RULE_CHECK` 阶段立即止损为 `insufficient`（止损率 **100.0%**），未触发昂贵终裁调用。
3. **不变量与成本可控**：全部 20 份样本 100% 满足 6 条硬不变量（`round<=2`、`judge_calls<=1`、`duplicate_tool_executions==0`、`invalid_evidence_accepted==0`、`judge_rule_overrides==0`、`tool_calls_after_terminal==0`），平均仅需 `2.45` 次确定性工具调用。

---

## 三、`--live --budget-cny 1.0` 在线对照实验运行前检查清单（供人工确认后手动运行）

> **费用门控提醒**：以下命令会调用真实付费大模型 API，须由人工确认 `.env` 配置与预算额度后手动执行，切勿在自动化测试中无审批运行。

- [ ] **1. 检查 `.env` 密钥配置**：确认已复制 `.env.example` 为 `.env`，并填入有效的 `DEEPSEEK_API_KEY`、`DOUBAO_API_KEY`（及备用 `QWEN_API_KEY`），且 `.env` 已被 `.gitignore` 忽略。
- [ ] **2. 先执行连通性探针**：运行 `python scripts/ping_models.py` 确认 DeepSeek / 豆包 / Qwen 接口可达且响应格式正常。
- [ ] **3. 确认单次预算硬上限**：默认传入 `--budget-cny 1.0`（或更低额度），确保触发超支时自动熔断 `BudgetExceededError`。
- [ ] **4. 执行 MVP 规模在线对照实验**：
  ```bash
  python -m evals.run_ablation --scale mvp --live --budget-cny 1.0
  ```
- [ ] **5. 回填实测结果并防泄露扫描**：
  - 查看 `workspace/outputs/evals/` 下生成的在线消融对比表；
  - 将在线 `--live` 实测准确率与真实费用回填至本文档及根目录 `README.md`；
  - 提交前务必执行 `python scripts/check_secrets.py` 与 `git status` 核查，确保无任何日志或 `.env` 泄露。
