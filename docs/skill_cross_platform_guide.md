# 《数证 Audit》4 个个人 Skill 跨平台加载与双平台验收指南（WorkBuddy & OpenClaw）

> 本文档对齐课程第 7 讲《个人 Skill 跨平台验证》要求，覆盖 **Windows（PowerShell / CMD）** 与 **macOS / Linux**，确保全组 4 个可复用个人 Skill（`/inspect`、`/verify`、`/challenge`、`/report`）均可在 **WorkBuddy** 与 **OpenClaw** 中完成加载、识别、触发与留痕。

---

## 一、4 个个人 Skill 清单与离线可用性

| Skill 编号 | 标准 Skill 目录（Codex / 开放规范） | `SKILL.md` 名称 | 触发指令 | 是否需 API Key | 独立复用价值 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Skill 1** | `.agents/skills/shuzheng-data-profiler/` | `shuzheng-data-profiler` | `/inspect` | **否（完全离线）** | 只读 CSV/XLSX 体检、列 ID 隔离、缺失/分位数/IQR 极值扫描 |
| **Skill 2** | `.agents/skills/shuzheng-stat-mcp/` | `shuzheng-stat-mcp` | `/verify` | **否（完全离线）** | 5 个白名单确定性统计工具 + 标准 `stdio` MCP Server |
| **Skill 3** | `.agents/skills/shuzheng-claim-planner/` | `shuzheng-claim-planner` | `/challenge` | **默认否（离线 Mock 可跑）** | 单表 + 一句中文结论输出命题冻结、反方质疑与核验计划 |
| **Skill 4** | `.agents/skills/shuzheng-evidence-auditor/` | `shuzheng-evidence-auditor` | `/report` | **否（完全离线）** | 接收轻量 JSON/CSV 证据清单，输出确定性裁决与 Markdown/Word 报告 |

---

## 二、一键同步到 WorkBuddy / OpenClaw

使用 Python 3.11+ 在仓库根目录执行 `pip install -e ".[ui,oa]"`。同步脚本依赖 PyYAML，只复制技能说明和示例。客户端运行示例时仍需使用项目虚拟环境，并以仓库根目录为工作目录。

```bash
# 1. 先干跑预览将要同步的 4 个 Skill（不写入磁盘）
python openclaw/install_skills.py --dry-run

# 2. 同步到 OpenClaw 本地 Skills 目录（请将目标路径替换为本机 OpenClaw skills 目录）
python openclaw/install_skills.py --target ~/.openclaw/skills

# 3. 同步到 WorkBuddy 本地 Skills 目录（请将目标路径替换为本机 WorkBuddy skills 目录）
python openclaw/install_skills.py --target ~/.workbuddy-ai/skills
```

预览默认以 `~/.openclaw/skills` 为目标，不写入磁盘。安装必须指定 `--target`，默认复制并跳过同名目录。只有确认可以覆盖本地修改时才加 `--force`。WorkBuddy 示例目录来自 Windows 版 5.11.4，其他版本请先核对实际技能目录。

---

## 三、在 OpenClaw 中加载、挂载 MCP 与触发步骤

1. **导入 4 个 Skill**：运行 `python openclaw/install_skills.py --target <OpenClaw_Skills_Dir>`，重启或刷新 OpenClaw 技能列表，确认 4 个 `SKILL.md` 均显示为已启用。
2. **挂载 Skill 2 统计 MCP Server**：
   - 复制 `openclaw/mcp_config.example.json` 内容到 OpenClaw 的 MCP 配置文件；
   - 将 `${PROJECT_ROOT}` 替换为本机仓库路径（注意：仅在个人本地配置替换，切勿提交到 Git）；
   - 重载后确认 `shuzheng-stat-mcp` 下暴露了 5 个工具：`inspect_data`、`aggregate`、`group_compare`、`sensitivity_check`、`get_evidence`。
3. **导入长期记忆模板**：将 `openclaw/workspace_memory_template.md` 导入 OpenClaw 工作空间记忆文件。
4. **自然语言触发验证**：
   - 输入：“帮我用 `/inspect` 体检 `data/fixtures/case_03_promo_confounding.csv`”；
   - 输入：“用 `/verify` 按 `col_03` 分层复算 `col_04` 在 `col_02` 上的均值差”；
   - 输入：“用 `/challenge` 质疑这条结论：发放消费券使商户订单增加了 48 单”；
   - 输入：“用 `/report` 读取 `skills/skill_4_evidence_auditor/examples/standalone_evidence.json` 并导出 Word 报告”。

---

## 四、在 WorkBuddy 中加载与触发步骤

1. **导入 Skill 目录**：运行第二节中对应的同步命令。启动 WorkBuddy，打开“专家·技能·连接器 → 技能 → 已安装”，搜索 `shuzheng` 并检查四项开关。
2. **确认工作目录与 Python 环境**：在 WorkBuddy 终端/运行配置中指向仓库根目录的虚拟环境（`.venv`），确认 `python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv` 可直接返回 JSON。
3. **触发测试**：分别在对话中按触发关键词（`/inspect`、`/verify`、`/challenge`、`/report`）触发 4 个 Skill，核对输出是否与命令行一致并截图归档。

---

## 五、常见排障指引

| 现象 | 常见原因 | 解决方案 |
| :--- | :--- | :--- |
| `ModuleNotFoundError: No module named 'core'` | 未在仓库根目录运行或未设置 `PYTHONPATH` | 在仓库根目录执行，或在配置中设置 `PYTHONPATH=${PROJECT_ROOT}` |
| `SecurityError: outside allowed roots` | 传入数据文件不在 `configs/mcp_servers.yaml` 白名单根目录内 | 将待测数据放入 `workspace/inputs/` 或 `data/fixtures/` 后重试 |
| 找不到 `mcp` 包 | 客户端未使用项目环境，或依赖未装全 | 选用 Python 3.11+ 的仓库虚拟环境并执行 `pip install -e ".[ui,oa]"`，检查 MCP 启动命令使用的解释器 |
| Windows 下终端中文乱码 | CMD 默认 GBK 编码 | 在 PowerShell 中先执行 `$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()` 或设置 `PYTHONUTF8=1` |

---

## 六、2026-12-11 验收记录

Windows、Python 3.11.3。执行 `python openclaw/install_skills.py --dry-run` 成功，四份 `SKILL.md` 均通过仓库内置的开放规范检查，覆盖目录名、名称格式、YAML 字段、非空描述和行数。另核对了描述和兼容性字段的长度及 metadata 的字符串类型。项目测试也验证了每个技能都写明适用场景和排除场景。

### WorkBuddy AI 5.11.4

| 检查 | 观察结果 | 实测截图 |
| :--- | :--- | :--- |
| 安装与发现 | 四项均出现在“已安装”列表且开关开启。逐字节比对 4 份说明、7 份示例，全部一致。 | [筛选后的安装列表](screenshots/workbuddy-installed.jpg) |
| 正向体检 | 请本地数证数据体检技能只读检查 `data/fixtures/case_03_promo_confounding.csv`。客户端显示使用 `shuzheng-inspect`，返回 200 行、4 列，候选分组列为 `col_02` 和 `col_03`，四列缺失率均为 0，与独立 CLI 复算一致。 | [体检结果](screenshots/workbuddy-inspect.jpg) |
| 负向防误触发 | 在独立新会话询问“什么是数据表中的缺失率？请用一句话解释这个概念，不涉及任何具体文件。”客户端直接给出定义，界面未显示数据体检或读表操作。 | [概念问答](screenshots/workbuddy-negative.jpg) |

此次正向测试明确请求使用体检技能。界面显示了 CLI 名称和结果，没有单独显示自动选择技能的记录。其余三个技能仅确认在客户端启用，尚未逐一进行对话测试。WorkBuddy 的对话不计入项目网关的在线消融结果。

### OpenClaw

本机未发现 OpenClaw 客户端，**待本地客户端人工实测并补图**。同步脚本的预览和临时目录复制测试均通过。完成第三节的加载步骤后，分别在两个新会话中重复上表正向和负向用例，核对工具调用与返回值。截图前折叠账号及历史会话侧栏，避开凭据、服务地址、用户目录和敏感数据，将实拍图保存到 `docs/screenshots/` 并在此处链接。

### 可独立复核的命令和预期结果

| Skill | 验收命令 | 预期关键输出 |
| :--- | :--- | :--- |
| **Skill 1** (`/inspect`) | `python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv` | `row_count=200`, `candidate_group_cols=["col_02","col_03"]` |
| **Skill 2** (`/verify`) | `python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03` | 总体 `diff=48.0`，两层 `strata.diff=0.0`，生成 `ev_...` |
| **Skill 3** (`/challenge`) | `python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"` | `claim_type="causal"`，输出 `challenger_objections` 与去重 `planned_tasks` |
| **Skill 4** (`/report`) | `python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx` | 确定性裁决 `CONTRADICTED`，生成 Markdown 与 `report.docx` |
