# 数证 Audit（Shuzheng Audit）

给数证一张 Excel 或 CSV 表，再给它一句想写进报告的话。它会检查这句话能否从表里算出来、换个分组是否还成立，以及哪些信息还缺着。报告保留证据编号，方便回查计算条件和结果。

## 从一家饮品店开始

**发券组平均每单多花 4 元，明天应该加倍发券吗？**

[观看 WorkBuddy 实机演示（31 秒，MP4）](./docs/classroom/workbuddy-demo.mp4) · 视频从选择订单表开始，展示如何提问、调用数证和核对证据，等待时间已剪短。

| 192 笔模拟订单 | 发券组每单实付 | 未发券组每单实付 | 发券组减未发券组 |
|---|---:|---:|---:|
| 全店 | 21 元 | 17 元 | +4 元 |
| 东区 | 24 元 | 26 元 | −2 元 |
| 西区 | 12 元 | 14 元 | −2 元 |

东区的平均每单实付更高。发券组有 75% 的订单来自东区，未发券组只有 25%。把两个校区混在一起，差额就反了。仅凭这张表，店长无法断定发券提高或降低了消费。

## 在线实测与复测记录（2026-12-21）

### 两个模型怎样合作核验一句话？

在另一份 200 家模拟商户的数据里，发券组每户平均多了 48 单。我们实际调用了 DeepSeek 和 MiniMax-M4 的 API，分别担任初审和反方。两者独立阅读同一份字段摘要，各自提出检查请求。MiniMax-M4 还指出，表里缺少发券前后的记录和发券依据。

系统把重复请求合并为三次本地计算。发券组有 90% 的商户参加大促，对照组只有 10%。分开比较后，参加大促的两组相差 0 单，没参加的两组也相差 0 单。**总体相差 48 单属实，但不能归功于发券。**

主流程首轮已经找到反证。团队另做了一次交叉复核，两款模型都引用了同一条分组证据 `ev_3d45cb76d639`。最终判断由规则引擎给出。

### 换一个模型，数证的结果还能复现吗？

在 WorkBuddy 里，HY4 和 GLM-5.3 Flash 分别使用数证。我们交替新建会话，每次明确要求使用数证核验同一张校园饮品店订单表，问题和附件保持一致。

| 模型 | 三轮任务耗时（秒） | 平均耗时 | 平均平台积分 | 均值、差额及证据引用均正确 |
|---|---|---:|---:|---:|
| HY4 | 68、62、54 | 61.3 秒 | 7.40 | 3/3 |
| GLM-5.3 Flash | 65、51、41 | 52.3 秒 | 1.86 | 3/3 |

六个独立运行编号对应相同的整体证据 `ev_bcf18f9f525f` 和分校区证据 `ev_2bf9ef6970c0`。这道题上 GLM 平均少用 74.8% 的积分。样本仅限一道题，不能推断长期成本优势，也不能据此判断模型能否自行选择数证。部分回答的因果解释仍然过强。

### 哪些错误让我们调整了规则？

双模型流程首轮在线核验 7 个案例，4 个符合预期。团队在独立修订版中修复两处问题，重新调用两个模型复测这两道原题。

| 问题 | 首次表现 | 改动和复测结果 |
|---|---|---|
| 营收从 100 万到 125 万，涨了 50% 吗？ | 程序未识别百分号，给出证据不足 | 补充百分号识别后，算出增长 25%，正确反驳原说法 |
| 20 行中只有 16 行可算，能判断全表吗？ | 系统按有效行支持了整表结论 | 增加数据覆盖检查后，正确提示证据不足 |

另一个案例中，“普遍高出”可能指均值更高，也可能指多数商户更高，需要先明确问题。没有对全部七题重新跑一轮在线测试。另有一项已知限制，近似值容差可能让“多 48 单”误过“至少多 50 单”的门槛。

以下提供系统架构、历史基准和部署方法。项目来自武汉大学《数字经济高级专题：智能工作流与多智能体构建》课程。

## 一、系统架构图（三权分立 + 6 阶段有界状态机）

```mermaid
flowchart LR
    U[业务声明 + 只读 CSV/XLSX] --> S1[1. INIT<br/>Skill 1 体检 + 命题冻结]
    S1 --> S2[2. BLIND_REVIEW<br/>本次初审 DeepSeek ‖ 反方 MiniMax-M4<br/>故障降级 Qwen]
    S2 --> S3[3. PLAN_AND_RUN_MCP<br/>request_key 去重 + 5 白名单统计 MCP]
    S3 --> S4{4. RULE_CHECK<br/>确定性状态位路由}
    S4 -->|决定性反证 / 缺口 / 提前收敛| S6[6. FINALIZE<br/>纯确定性 classify + MD/DOCX 报告]
    S4 -->|第 1 轮存在未决争议| S5A[5A. CROSS_REVIEW<br/>5 枚举增量 / 防复读 NO_PROGRESS]
    S5A --> S3
    S4 -->|12 项门控全过且开启终裁| S5B[5B. FINAL_JUDGE<br/>盲化复核 <=1 次 + 机械核验]
    S5B --> S4
```

---

## 二、历史基准与对照实验

下列 20 案用于比较不同系统配置，使用测试模型输出和本地计算。上文的在线实测单独统计。

### 2026-12-11 离线复测（20 案）

使用 Python 3.11.3、MCP 1.30.0 和 pandas 3.1.1，在 `MOCK_MODE=true` 下运行全量 pytest。下表取自 `test_ablation_r5_outperforms_r0_r1_r2_on_20_cases` 生成的 80 条记录。R0 与 R1 不调用统计工具，R2 与 R5 通过真实 stdio 子进程取证。费用按配置模拟，真实支出为 0 元。

| 系统 | 裁决正确 | 误判 verified | 缺口止损 | 不变量合规 | 平均工具调用 | 模拟总费用（元） |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| R0 固定脚本 | 8/20（40%） | 12/15（80%） | 0/4 | 20/20 | 0.00 | 0.000000 |
| R1 单模型裸答 | 5/20（25%） | 15/15（100%） | 0/4 | 20/20 | 0.00 | 0.006716 |
| R2 单模型 + MCP | 9/20（45%） | 2/15（13.3%） | 4/4 | 20/20 | 1.00 | 0.050092 |
| R5 完整流程 | 20/20（100%） | 0/15（0%） | 4/4 | 20/20 | 2.45 | 0.079564 |

误判率只统计不允许 `verified` 的 15 案，止损率只统计唯一允许结论为 `insufficient` 的 4 案。R5 正确裁决全部 20 案。R2 的准确率和误判率与 11 月 29 日记录不同，旧记录单独保留。

### 2026-11-29 离线基准（原记录）

详见[离线消融报告与在线复测步骤](./docs/ablation_results_offline.md)。

| 系统变体 | 样本数 | 裁决准确率 | 误判 `verified` 率（越低越好） | 缺口止损率（`insufficient`） | 6 不变量合规率 | 平均工具调用 | 模拟费用（CNY） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **R0_fixed_script** | 20 | 40.0% | 80.0% | 0.0% | 100.0% | 1.00 | 0.000000 |
| **R1_single_llm_bare** | 20 | 25.0% | 100.0% | 0.0% | 100.0% | 0.00 | 0.010000 |
| **R2_single_agent_mcp** | 20 | 60.0% | 26.7% | 100.0% | 100.0% | 1.00 | 0.000000 |
| **R5_shuzheng_audit** | 20 | **100.0%** | **0.0%** | **100.0%** | **100.0%** | 2.45 | 0.070360 |

---

## 二（续）、真实公开表格与一般 Excel 开放自动规划实测（2026-12-18）

在 20 案核心系统消融之外，项目进一步在 WorkBuddy 真实客户端上构建了受控单次盲测桥（[`workflows/blind_probe.py`](./workflows/blind_probe.py)）、一般 Excel 受限自动规划器（[`workflows/auto_planner.py`](./workflows/auto_planner.py)）、跨会话失效硬拦截与严格只读离线审计（[`workbuddy/audit_sessions.py`](./workbuddy/audit_sessions.py)），完成三层递进验证（各批次按版本独立计分，**绝不混并**）：

1. **四张真实公开表（UCI CC BY 4.0：批发采购 S01、直播互动 S02、零售交易 S03、快递缺勤 S04）**：
   - **预生成回执 A/B 对照**（16 会话 / 48 判断，结论均 12/12 正确）：相对读原表，预生成回执耗时下降 **64.83%–77.14%**、积分下降 **94.48%–96.23%**（*严格限定于预生成回执口径，不含取证开销*）。
   - **R3b 预登记实时调用基线**（8 会话 / 24 判断，均正确、0 缓存复用）：HY4 触发 **4/4**，GLM-5.3-Flash 触发 **2/4**；通过只读后台会话审计定位到 GLM 在 S03/S04 路由至内置表格代理（单轮耗 120s/13.00 积分与 257s/15.05 积分），据此泛化了 `SKILL.md` 触发描述。
2. **独立留出集（H01 电商促销审计 600 行 + H02 SaaS 账单审计 800 行，`mode=open` 无预登记开放规划）**：
   - 初版的四个会话都找到了数证，其中三个成功取得计算结果。GLM 查促销表时没能提交有效的计划。下表使用修复版（`96b990d`）的记录。
   - **冻结 v2（实时 `mode=open` 现场取证）vs 双同伴独立原生对照组（8 会话 / 32 判断）**：

| 模型 | 组别 | H01（耗时 / 积分） | H02（耗时 / 积分） | 合计耗时（降幅） | 合计积分（降幅） | 标签正确 | 理由/口径瑕疵 |
|---|---|---:|---:|---:|---:|---:|---:|
| **HY4** | 双同伴原生均值 *(同伴1 / 同伴2)* | 86.5s / 8.19 | 75.0s / 7.48 | 161.5s *(171s / 152s)* | 15.67 *(14.77 / 16.56)* | 16/16 | 0 *(同伴2自报 `claude-opus-6`)* |
| **HY4** | **数证 `mode=open` v2** | **47s / 7.50** | **44s / 7.17** | **91s（降 43.7%）** | **14.67（降 6.4%）** | **8/8** | **0** *(触发 2/2，重复 0)* |
| **GLM-5.3-Flash** | 双同伴原生均值 *(同伴1 / 同伴2)* | 169.0s / 3.37 | 103.5s / 16.55 | 272.5s *(315s / 230s)* | 19.92 *(33.80 / 6.03)* | 16/16 | **1** *(同伴2 H01Q2 误用 2.5%/97.5%)* |
| **GLM-5.3-Flash** | **数证 `mode=open` v2** | **42s / 1.95** | **44s / 2.06** | **86s（降 68.4%）** | **4.01（降 79.9%）** | **8/8** | **0** *(触发 2/2，重复 0)* |
| **双模型合计** | **数证 v2 vs 原生均值** | — | — | **177s vs 434s（降 59.2%）** | **18.68 vs 35.58（降 47.5%）** | **100%** | **数证组未发现口径错误** |

两种方法都答对了全部判断题。用数证时，HY4 和 GLM 核对两张表的总耗时分别缩短 43.7% 和 68.4%。两款模型也都指出了证据缺口：促销表缺成本，无法计算毛利率；账单有冲销记录，缺少流水，无法确认退款到账。设备和积分倍率存在差异，不能把平台积分直接换算为 Token。

团队加入计划模板、统一字段校验后，用相同的两款模型和两张表复测。成功取证从 3/4 次提高到 4/4 次，判断正确数从 13/16 提高到 16/16，累计用时从 580 秒降到 177 秒。

---

## 三、四人组分工与 4 个独立个人 Skill 映射表

> 全部 4 个 Skill 均按 Agent Skills 开放规范组织于 `.agents/skills/shuzheng-*/SKILL.md`（目录名与 `name` 严格一致，兼容 Codex / WorkBuddy / OpenClaw 及 Windows / macOS / Linux），脱离主工作流均可独立运行。

| 成员 | 当前角色与职责 | 负责个人 Skill | 独立复用用途 | CLI 入口（安装后支持跨目录直接调用） |
| :--- | :--- | :--- | :--- | :--- |
| **钟国铭** | 项目负责人 / 核心主开发 & 系统总集成 | **Skill 1**（`shuzheng-data-profiler`） | 只读 CSV/XLSX 体检、`col_01..` 表头物理隔离、缺失/极值扫描（完全离线） | `shuzheng-inspect inspect` / `python -m skills.skill_1_data_profiler.cli inspect` |
| **刘大恺** | 辅助开发 / MCP 与 OpenClaw 共建 | **Skill 2**（`shuzheng-stat-mcp`） | 5 个白名单确定性统计工具 + 标准 `stdio` MCP Server（完全离线） | `shuzheng-verify verify` / `python -m skills.skill_2_stat_mcp.cli verify` |
| **苏二磊** | 原生模型测试、消耗积分与运行时长汇总（兼 Skill 3） | **Skill 3**（`shuzheng-claim-planner`） | 单表 + 一句中文结论输出命题冻结、反方质疑清单与核验计划（离线 Mock 可跑） | `shuzheng-challenge challenge` / `python -m skills.skill_3_claim_planner.cli challenge` |
| **李蟠芃** | 原生模型测试、消耗积分与运行时长汇总（兼 Skill 4） | **Skill 4**（`shuzheng-evidence-auditor`） | 独立接收轻量 JSON/CSV 证据清单或状态包，输出确定性裁决与 MD/Word 报告（完全离线） | `shuzheng-report report` / `python -m skills.skill_4_evidence_auditor.cli report` |

---

## 四、快速安装、Office 办公流示例与 WorkBuddy / OpenClaw 挂载

### 1. 安装与基础自检
```bash
python3.11 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[ui,oa]"   # 包含 openpyxl 与 python-docx（无安装时内置纯标准库 OOXML 回退）
pytest -v
python scripts/check_secrets.py
```

### 2. Office 办公流示例（`.xlsx` 安全只读 + `--export-docx` Word 报告导出）
```bash
# 读取含多渠道混淆、空值与脏表头的 Excel 运营月报并导出正式 Word 报告（report.docx）
python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops
python -m workflows.cli audit --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops --claim "发放门店优惠券使月均订单增加了 60 单。" --export-docx

# Skill 4 独立通用模式（轻量证据 JSON 清单）+ 导出 Word 报告
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx
```

### 3. WorkBuddy / OpenClaw 快速挂载指引
```bash
# 1. 干跑预览同步 4 个个人 Skill（跨平台兼容 Windows / macOS / Linux）
python openclaw/install_skills.py --dry-run

# 2. 按客户端选择目标目录。默认跳过同名技能
python openclaw/install_skills.py --target ~/.openclaw/skills
python openclaw/install_skills.py --target ~/.workbuddy-ai/skills
```
- [WorkBuddy 安装、正向体检与防误触发截图](./docs/skill_cross_platform_guide.md#六2026-12-11-验收记录)。OpenClaw 已通过脚本预览，客户端待测。
- 标准 `stdio` MCP 配置模板：[`openclaw/mcp_config.example.json`](./openclaw/mcp_config.example.json)
- 个人工作台长期记忆模板：[`openclaw/workspace_memory_template.md`](./openclaw/workspace_memory_template.md)
- 端到端自然语言交互剧本与双端互补说明：[`docs/openclaw_workbench_integration.md`](./docs/openclaw_workbench_integration.md)

### 4. 消融评测与 Streamlit 观测看板
```bash
python data/generate_benchmark.py --scale full
python -m evals.run_ablation --scale full

# 配好环境变量后，可使用真实 API 运行有界在线对照实验
MOCK_MODE=false python scripts/ping_models.py --challenger minimax && \
  python -m evals.run_ablation --scale mvp --live --challenger minimax --budget-cny 1.0

# 启动极简 Streamlit 过程观测台
streamlit run app/dashboard.py
```

以上探针命令使用 Bash。PowerShell 下先执行 `$env:MOCK_MODE="false"`，再执行探针和消融命令，结束后恢复 `$env:MOCK_MODE="true"`。仅在两端探针通过后运行消融。省略 `--challenger` 时使用本地配置的反方模型，复现本次分工请显式指定 `minimax`。探针单独计费，若共用 1 元预算，先按[复测步骤](./docs/ablation_results_offline.md)扣减探针费用。

离线模式也会为每次审计启动本地统计 MCP 子进程。在线模式下，R1 调用初审模型，R2 使用单模型加 MCP，R5 使用双模型加 MCP。四组共享本次在线实验预算，`--budget-cny` 只能调低 `MAX_TASK_BUDGET_CNY`。路由器按 `configs/models.yaml` 的单价对每次请求预留费用，重试和 Qwen 降级也经过预算检查。完成的在线报告在 `workspace/outputs/evals/live/`，离线报告在其上一级目录。

---

## 五、核心文档导航

- **项目选题与任务说明书（第 5 讲）**：[`docs/project_proposal.md`](./docs/project_proposal.md)
- **V2 架构蓝图、12 项门控清单与 T01–T12 测试矩阵**：[`docs/BLUEPRINT_v2.md`](./docs/BLUEPRINT_v2.md)
- **4 个 Skill 双平台跨平台加载与验收指南（第 7 讲）**：[`docs/skill_cross_platform_guide.md`](./docs/skill_cross_platform_guide.md)
- **OpenClaw 个人工作台集成方案（第 8 讲）**：[`docs/openclaw_workbench_integration.md`](./docs/openclaw_workbench_integration.md)
- **随机抽签答辩大白话速查、高频 FAQ 与第 9 讲 Harness 对齐表**：[`docs/defense_qa_cheatsheet.md`](./docs/defense_qa_cheatsheet.md)
- **四人协作 Git 分支与 PR 任务卡**：[`docs/team_collaboration_plan.md`](./docs/team_collaboration_plan.md)
- **离线全量消融实测报告与 `--live` 运行前清单**：[`docs/ablation_results_offline.md`](./docs/ablation_results_offline.md)
- **真实脱敏数字经济业务案例来源与合规说明**：[`data/fixtures/SOURCES.md`](./data/fixtures/SOURCES.md)
- **WorkBuddy 单次取证、跨会话防重与只读离线审计**：[`workbuddy/README.md`](./workbuddy/README.md)
- **留出集同条件配对实验方案与发包评核工具**：[`docs/HOLDOUT_PAIRED_STUDY.md`](./docs/HOLDOUT_PAIRED_STUDY.md)
- **离线交互式课堂动画演示页（浏览器直接打开）**：[`docs/demo_animation.html`](./docs/demo_animation.html)
- **2 分钟课堂离线稳态 Live Demo 脚本**：[`scripts/demo_classroom.py`](./scripts/demo_classroom.py)
- **同伴 / 6.3 Astra 展示视频制作完整资料包**：[`docs/VIDEO_PRODUCTION_BRIEF.md`](./docs/VIDEO_PRODUCTION_BRIEF.md)
