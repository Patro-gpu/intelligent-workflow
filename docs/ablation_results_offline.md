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

| 系统变体 | 样本数 | 裁决准确率 | 误判 `verified` 率（越低越好） | 缺口止损率（`insufficient`） | 6 条不变量合规率 | 平均工具调用 | 模拟总费用（CNY） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **R0_fixed_script**（固定均值脚本） | 20 | 40.0% | 80.0% | 0.0% | 100.0% | 1.00 | 0.000000 |
| **R1_single_llm_bare**（单模型裸答） | 20 | 25.0% | 100.0% | 0.0% | 100.0% | 0.00 | 0.010000 |
| **R2_single_agent_mcp**（单 Agent + MCP） | 20 | 60.0% | 26.7% | 100.0% | 100.0% | 1.00 | 0.000000 |
| **R5_shuzheng_audit**（完整数证 Audit） | 20 | **100.0%** | **0.0%** | **100.0%** | **100.0%** | 2.45 | 0.070360 |

### 实测结论分析
1. **压低误判 `verified` 率的核心机制**：R0（80.0%）与 R1（100.0%）在面对大促混淆、分母口径错与头部极值时极易盲目给出 `verified`；R2（单 Agent + MCP）虽能通过缺口校验将误判率降至 26.7%，但缺少反方视角触发分层与缩尾敏感性检验，仍会被辛普森悖论与极值误导；完整 R5 通过“初审 + 反方质疑 + 白名单 MCP 分层/缩尾复算 + 确定性 `classify(state)`”将误判率压至 **0.0%**。
2. **因果缺口主动止损**：4 份缺失关键控制变量的案例均在 `RULE_CHECK` 阶段立即止损为 `insufficient`（止损率 **100.0%**），未触发昂贵终裁调用。
3. **不变量与成本可控**：全部 20 份样本 100% 满足 6 条硬不变量（`round<=2`、`judge_calls<=1`、`duplicate_tool_executions==0`、`invalid_evidence_accepted==0`、`judge_rule_overrides==0`、`tool_calls_after_terminal==0`），平均仅需 `2.45` 次确定性工具调用。

---

## 三、接力复测

### 2026-12-11 在线 MVP 状态

计划用 DeepSeek 初审、MiniMax-M4 反方，关闭终裁。模型探针在本地凭据检查时停止，未向服务商发出请求，消耗 0 Token、0 元。未启动 7 案、4 组的在线消融，准确率、耗时、Token 用量和费用均无实测值。下方离线结果不能用于推断在线模型表现。

### 2026-12-11 离线复测（20 案）

使用 Python 3.11.3、MCP 1.30.0 和 pandas 3.1.1，在 `MOCK_MODE=true` 下运行全量 pytest。下表取自 `test_ablation_r5_outperforms_r0_r1_r2_on_20_cases` 生成的 80 条记录。R0 与 R1 不调用统计工具，R2 与 R5 通过真实 stdio 子进程取证。费用按配置模拟，真实支出为 0 元。

| 系统 | 裁决正确 | 误判 verified | 缺口止损 | 不变量合规 | 平均工具调用 | 模拟总费用（元） |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| R0 固定脚本 | 8/20（40%） | 12/15（80%） | 0/4 | 20/20 | 0.00 | 0.000000 |
| R1 单模型裸答 | 5/20（25%） | 15/15（100%） | 0/4 | 20/20 | 0.00 | 0.006716 |
| R2 单模型 + MCP | 9/20（45%） | 2/15（13.3%） | 4/4 | 20/20 | 1.00 | 0.050092 |
| R5 完整流程 | 20/20（100%） | 0/15（0%） | 4/4 | 20/20 | 2.45 | 0.079564 |

误判率只统计不允许 `verified` 的 15 案，止损率只统计唯一允许结论为 `insufficient` 的 4 案。R5 正确裁决全部 20 案。R2 的准确率和误判率与 11 月 29 日记录不同，旧记录单独保留。

## 四、在线复测步骤

1. 使用仓库虚拟环境，仅在本机环境中配置 `DEEPSEEK_API_KEY` 与 `MINIMAX_API_KEY`。默认反方仍为豆包。以下示例的 `--challenger minimax` 只改变本次在线实验的反方，保留已有 Qwen 备用路径。
2. 在 PowerShell 中执行下列探针。两端都要返回有效文本和 JSON。若失败，先排查本地密钥、模型名和服务端点，勿公开原始错误、地址或密钥。

   ```powershell
   $env:MOCK_MODE = "false"
   python scripts/ping_models.py --challenger minimax
   ```

3. 探针和消融分别计费。若总预算为 1 元，先从 1 元扣除探针和此前各次尝试的已用及保守预留金额，再将消融参数降至剩余额度，并遵守更低的环境上限。下例展示 1 元的消融上限。R0、R1、R2、R5 共用一个预算，默认关闭终裁。

   ```powershell
   python -m evals.run_ablation --scale mvp --live --challenger minimax --budget-cny 1.0
   $env:MOCK_MODE = "true"
   ```

4. 检查 `workspace/outputs/evals/live/<运行目录>/`。只有 7 案 × 4 组共 28 条完整记录和正式报告都存在，才汇总在线指标。仅有 `ablation_results.partial.csv` 时记录停止原因。逐次核查实际模型、降级和用量，按配置单价计算的金额是估算值，失败请求的预留金额不能当作账单。另行记录整次运行的墙钟耗时。
5. 仅将脱敏汇总写入本文和 README。提交前运行 `python scripts/check_secrets.py` 并核对 Git 状态。
