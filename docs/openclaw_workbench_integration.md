# 《数证 Audit》OpenClaw 个人 AI 工作台集成方案

> 本文档对齐课程第 8 讲《OpenClaw 个人工作台集成》要求，说明如何将《数证 Audit》的 4 个标准 Skill、白名单统计 MCP Server 与长期记忆模板接入 OpenClaw，形成日常可用的个人数字经济数据审计工作台。

---

## 一、定位互补：OpenClaw 个人工作台 vs. Streamlit 观测看板

本系统并非二选一，而是“**日常工作台 + 答辩观测台**”的双端协同架构：

| 维度 | OpenClaw 个人 AI 工作台 | Streamlit 过程观测看板（`app/dashboard.py`） |
| :--- | :--- | :--- |
| **核心定位** | 日常自然语言调度入口、个人 Skill/MCP 挂载中枢、长期审计记忆沉淀 | 状态轨迹可视化演示台、R2 vs R5 对照展示、6 条不变量合规监控 |
| **典型使用场景** | 平时拿到业务报表/论文数据，直接用自然语言依次唤起 `/inspect` → `/verify` → `/challenge` → `/report` | 课堂答辩、团队联调、消融对比复盘与证据账本逐条核查 |
| **核心产出** | 实时交互结论 + 导出 `report.docx` + 更新 `workspace_memory_template.md` 口径陷阱库 | 完整 `trace.json` 状态机流转视图、证据账本表与不变量绿灯徽章 |
| **安全边界** | 通过 `openclaw/mcp_config.example.json` 仅挂载 5 个白名单统计工具，不开放任意 Shell/SQL 执行 | 只读加载沙箱数据与 `workspace/outputs/` 结果 |

---

## 二、快速集成清单（3 步上线）

1. **同步 4 个个人 Skill**：
   ```bash
   python openclaw/install_skills.py --target ~/.openclaw/skills --dry-run
   python openclaw/install_skills.py --target ~/.openclaw/skills --force
   ```
2. **配置受控统计 MCP Server**：参考 [`openclaw/mcp_config.example.json`](../openclaw/mcp_config.example.json)，将 `skills.skill_2_stat_mcp.server` 以 `stdio` 方式注册到 OpenClaw（将 `${PROJECT_ROOT}` 替换为本机仓库目录）。
3. **初始化长期记忆**：将 [`openclaw/workspace_memory_template.md`](../openclaw/workspace_memory_template.md) 复制为 OpenClaw 工作台记忆文件，用于沉淀口径陷阱与历史审计记录。

---

## 三、端到端自然语言交互剧本（从数据体检到记忆沉淀）

以下剧本以“消费券辛普森悖论”为例，演示用户在 OpenClaw 对话窗中的完整 5 步自然语言工作流：

### Step 1：数据体检（触发 Skill 1 `/inspect`）
- **用户输入**：
  > 帮我用 `/inspect` 检查 `data/fixtures/case_03_promo_confounding.csv`，看看有没有缺失值、极值，以及哪些列可以做分组或分层。
- **OpenClaw 调度动作**：调用 `shuzheng-data-profiler`，只读注册数据并返回 `col_01..col_04` 安全映射与质量摘要。
- **关键结果**：确认 200 行数据无缺失，候选分组/分层列为 `col_02`（`coupon_given`）与 `col_03`（`is_promo`），数值指标列为 `col_04`（`orders`）。

### Step 2：调用白名单统计 MCP 复算分层结果（触发 Skill 2 `/verify`）
- **用户输入**：
  > 业务方说“发放消费券使商户订单增加了 48 单”，帮我调用统计 MCP 按 `col_03`（是否大促）分层复算一下 `col_04` 在 `col_02` 上的均值差。
- **OpenClaw 调度动作**：通过 `shuzheng-stat-mcp` 的 `group_compare(target_col_id="col_04", group_col_id="col_02", stratify_col_id="col_03")` 执行纯确定性复算。
- **关键结果**：总体差值确为 `+48.0`，但在 `is_promo=0` 与 `is_promo=1` 两个分层内，组间差值均严格为 `0.0`，同时落盘唯一 `evidence_id`。

### Step 3：触发反方质疑与规划核对（触发 Skill 3 `/challenge`）
- **用户输入**：
  > 用 `/challenge` 对这句话做一轮反方质疑，看看还有没有漏查的风险点：“发放消费券使商户订单增加了 48 单。”
- **OpenClaw 调度动作**：调用 `shuzheng-claim-planner`，冻结 `ClaimSpec(claim_type="causal", target_value=48.0)`，输出反方质疑清单（大促混淆分层 + 5% 缩尾敏感性检验）及去重后的验证任务。

### Step 4：生成确定性审计报告与 Word 正式稿（触发 Skill 4 `/report`）
- **用户输入**：
  > 把刚才的核验证据通过 `/report` 出具正式审校结论，并顺便导出 Word 版（`--export-docx`）发给业务负责人。
- **OpenClaw 调度动作**：调用 `shuzheng-evidence-auditor`（兼容独立 JSON 证据清单或状态包），运行 `classify(state)` 确定性裁决为 **`CONTRADICTED`**，输出绑定 `evidence_id` 的 `report.md`、`verdict.json` 以及排好版的 `report.docx`。

### Step 5：沉淀新发现的口径陷阱至长期记忆
- **用户输入**：
  > 把这次“发券叠加平台大促导致辛普森悖论”的案例记入我的 OpenClaw 长期记忆台账。
- **OpenClaw 调度动作**：在 `workspace_memory_template.md` 的“历史审计任务沉淀台账”中追加本次记录（标注命中 `TRAP-02`、关键 `evidence_id` 及“先按大促分层再评估发券净效应”的复盘备忘），供后续审校类似月报时自动提醒。
