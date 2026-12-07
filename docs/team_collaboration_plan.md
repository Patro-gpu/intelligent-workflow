# 《数证 Audit》四人协作 Git 分支与 PR 任务卡（过程留痕计划）

> **当前仓库协作现状说明**：经盘点，仓库前期架构与主体代码主要由 **钟国铭**（`Patro-gpu`）推进，**刘大恺** 协助辅助开发与模块共建，其余两名同学（`[成员C（待加入）]`、`[成员D（待加入）]`）尚未正式进入仓库提交代码。  
> 为满足课程考核“全员 Git 协作与测试留痕”及期末个人《项目报告》要求，本计划为 4 位成员设计了**互不冲突的独立分支、最小化 PR 认领清单与验收命令**，尤其为尚未加入的两位同学提供了低门槛、高价值的切入任务。

---

## 一、分支策略与提交红线

- **主干保护**：`main` 为稳定发布分支，禁止强推（`git push --force`）；日常开发统一从 `dev` 切出各自特性分支，自测通过后以 `--no-ff` 或 GitHub PR 合并回 `dev`。
- **提交前必跑门禁**：
  ```bash
  pytest -v
  python scripts/check_secrets.py
  ```
- **密钥红线**：严禁提交 `.env`、真实 API Key 或未脱敏数据；截图归档前须遮挡密钥与敏感路径。

---

## 二、4 位成员独立分支与 PR 任务卡

### PR 卡 1 — 钟国铭（项目负责人 / 主开发）
- **建议分支**：`feat/skill-1-profiler`（及核心主干维护分支）
- **核心认领范围**：
  - [x] 仓库骨架、冻结契约 `core/schema.py`、安全层 `core/security.py`、6 阶段状态机 `workflows/state_machine.py`
  - [x] Skill 1（`skills/skill_1_data_profiler/`）核心代码、`SKILL.md` 与单测
  - [ ] 在 WorkBuddy 与 OpenClaw 中完成 Skill 1（`/inspect`）实测并提交截图至 `docs/screenshots/wb_oc_skill1_inspect.png`
  - [ ] Review 并合并其他三位成员的 PR 至 `dev`，最终合并发布至 `main`
- **自测命令**：
  ```bash
  pytest skills/skill_1_data_profiler/tests/test_skill_1.py -v
  python -m skills.skill_1_data_profiler.cli inspect --data data/fixtures/case_09_ecommerce_ops_report.xlsx --sheet Monthly_Ops
  ```

### PR 卡 2 — 刘大恺（辅助开发 / 核心共建）
- **建议分支**：`feat/skill-2-mcp-openclaw`
- **核心认领范围**：
  - [ ] 复核并维护 Skill 2（`skills/skill_2_stat_mcp/`）5 个白名单工具与 `FastMCP` `stdio` 服务，在 Python 3.11+ 环境补充真实 `stdio` MCP 协议联调测试记录
  - [ ] 在本机实测 `openclaw/install_skills.py` 与 `openclaw/mcp_config.example.json` 挂载流程，将实测截图归档至 `docs/screenshots/wb_oc_skill2_verify.png`
  - [ ] 补充 1–2 条 `Skill 2` 边界单测（如空分组、过滤条件组合或 `.xlsx` 分层复算）并提交 PR
- **自测命令**：
  ```bash
  pytest skills/skill_2_stat_mcp/tests/test_skill_2.py -v
  python -m skills.skill_2_stat_mcp.cli verify --data data/fixtures/case_03_promo_confounding.csv --tool group_compare --target-col col_04 --group-col col_02 --stratify-col col_03
  python openclaw/install_skills.py --target ./tmp_openclaw_skills --dry-run
  ```

### PR 卡 3 — `[成员C（待加入）]`（Skill 3 主理人 / OA 案例与双平台验证）
- **建议分支**：`feat/skill-3-oa-fixtures`
- **低门槛接入认领清单**（加入后可直接按序完成）：
  - [ ] 补填自己在 `docs/project_proposal.md` 与 `README.md` 中的真实姓名
  - [ ] 审阅 `configs/prompts/` 下 4 份提示词模板，完善 `skills/skill_3_claim_planner/README.md` 中的中文业务场景示例
  - [ ] 参考 `data/fixtures/SOURCES.md`，新增 1 份自己熟悉的脱敏数字经济业务小案例（如短视频带货转化率或网约车高峰订单表）及对应测试
  - [ ] 在 WorkBuddy 与 OpenClaw 中完成 Skill 3（`/challenge`）实测，截图归档至 `docs/screenshots/wb_oc_skill3_challenge.png` 并勾选 `docs/skill_cross_platform_guide.md` 验收表
- **自测命令**：
  ```bash
  pytest skills/skill_3_claim_planner/tests/test_skill_3.py -v
  python -m skills.skill_3_claim_planner.cli challenge --data data/fixtures/case_03_promo_confounding.csv --claim "发放消费券使商户订单增加了 48 单。"
  ```

### PR 卡 4 — `[成员D（待加入）]`（Skill 4 主理人 / 专职测试、消融评测与安全 QA）
- **建议分支**：`feat/skill-4-qa-defense`
- **低门槛接入认领清单**（加入后可直接按序完成）：
  - [ ] 补填自己在 `docs/project_proposal.md` 与 `README.md` 中的真实姓名
  - [ ] 实测 Skill 4 独立通用输入模式（JSON / CSV 证据清单）与 `--export-docx` Word 报告排版效果，截图归档至 `docs/screenshots/wb_oc_skill4_report.png`
  - [ ] 担任专职 QA：复核 T01–T12 验收矩阵与 `scripts/check_secrets.py` 扫描结果；在组长确认 API 额度后，按 `docs/ablation_results_offline.md` 清单执行在线 `--live --budget-cny 1.0` 对照实验并回填数据至 `README.md`
  - [ ] 结合 `docs/defense_qa_cheatsheet.md` 组织一次全组 4 人随机抽签模拟答辩并记录改进项
- **自测命令**：
  ```bash
  pytest skills/skill_4_evidence_auditor/tests/test_skill_4.py tests/test_verdict_acceptance.py -v
  python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx
  python scripts/check_secrets.py
  ```

---

## 三、PR 提交模板（供成员复用）

```markdown
## 变更说明
- 负责成员：<姓名>（对应 Skill <1/2/3/4>）
- 关联任务卡：PR 卡 <1/2/3/4>
- 核心改动：<简述新增测试、实测记录或文档完善>

## 本地验收自检
- [ ] `pytest -v` 全部通过
- [ ] `python scripts/check_secrets.py` 0 告警
- [ ] 无 `.env`、真实 API Key 或未清理临时文件进入 `git status`
```
