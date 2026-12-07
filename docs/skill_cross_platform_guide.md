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

仓库内置跨平台同步脚本 `openclaw/install_skills.py`（兼容 Windows 与 macOS/Linux，使用相对路径与标准库）：

```bash
# 1. 先干跑预览将要同步的 4 个 Skill（不写入磁盘）
python openclaw/install_skills.py --target ./tmp_openclaw_skills --dry-run

# 2. 同步到 OpenClaw 本地 Skills 目录（请将目标路径替换为本机 OpenClaw skills 目录）
python openclaw/install_skills.py --target ~/.openclaw/skills --force

# 3. 同步到 WorkBuddy 本地 Skills 目录（请将目标路径替换为本机 WorkBuddy skills 目录）
python openclaw/install_skills.py --target ~/.workbuddy/skills --force
```

> **Windows PowerShell 说明**：上述命令在 PowerShell 中完全通用，默认使用 `--mode copy` 复制目录，避免 Windows 环境下创建符号链接需要管理员权限的问题。

---

## 三、在 OpenClaw 中加载、挂载 MCP 与触发步骤

1. **导入 4 个 Skill**：运行 `python openclaw/install_skills.py --target <OpenClaw_Skills_Dir> --force`，重启或刷新 OpenClaw 技能列表，确认 4 个 `SKILL.md` 均显示为已启用。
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

1. **导入 Skill 目录**：在 WorkBuddy 的“技能 / Skills”管理面板中选择“导入本地技能目录”，或通过 `install_skills.py --target <WorkBuddy_Skills_Dir> --force` 同步全部 4 个包含 `SKILL.md` 的子目录。
2. **确认工作目录与 Python 环境**：在 WorkBuddy 终端/运行配置中指向仓库根目录的虚拟环境（`.venv`），确认 `python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv` 可直接返回 JSON。
3. **触发测试**：分别在对话中按触发关键词（`/inspect`、`/verify`、`/challenge`、`/report`）触发 4 个 Skill，核对输出是否与命令行一致并截图归档。

---

## 五、常见排障指引

| 现象 | 常见原因 | 解决方案 |
| :--- | :--- | :--- |
| `ModuleNotFoundError: No module named 'core'` | 未在仓库根目录运行或未设置 `PYTHONPATH` | 在仓库根目录执行，或在配置中设置 `PYTHONPATH=${PROJECT_ROOT}` |
| `SecurityError: outside allowed roots` | 传入数据文件不在 `configs/mcp_servers.yaml` 白名单根目录内 | 将待测数据放入 `workspace/inputs/` 或 `data/fixtures/` 后重试 |
| `mcp` 包未安装（仅影响 `server.py`） | 当前环境为 Python 3.9，未安装 `mcp>=1.0` | 升级至 Python 3.11+ 并执行 `pip install -e .`；CLI 模式在 Python 3.9+ 可直接离线运行 |
| Windows 下终端中文乱码 | CMD 默认 GBK 编码 | 在 PowerShell 中先执行 `$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()` 或设置 `PYTHONUTF8=1` |

---

## 六、双平台实测验收记录表（人工截屏归档用）

> 完成 WorkBuddy 与 OpenClaw 图形界面实测后，请将截图保存至 `docs/screenshots/`（注意脱敏，切勿露出 `.env` 或 API Key），并回填下表用于个人项目报告。

| Skill | 验收命令 | 预期关键输出 | WorkBuddy 实测状态 | OpenClaw 实测状态 | 截图归档路径占位 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Skill 1** (`/inspect`) | `python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_03_promo_confounding.csv` | `row_count=200`, `candidate_group_cols=["col_02","col_03"]` | `[ ] 待测` | `[ ] 待测` | `docs/screenshots/wb_oc_skill1_inspect.png` |
| **Skill 2** (`/verify`) | `python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03` | 总体 `diff=48.0`，两层 `strata.diff=0.0`，生成 `ev_...` | `[ ] 待测` | `[ ] 待测` | `docs/screenshots/wb_oc_skill2_verify.png` |
| **Skill 3** (`/challenge`) | `python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"` | `claim_type="causal"`，输出 `challenger_objections` 与去重 `planned_tasks` | `[ ] 待测` | `[ ] 待测` | `docs/screenshots/wb_oc_skill3_challenge.png` |
| **Skill 4** (`/report`) | `python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx` | 确定性裁决 `CONTRADICTED`，生成 Markdown 与 `report.docx` | `[ ] 待测` | `[ ] 待测` | `docs/screenshots/wb_oc_skill4_report.png` |
