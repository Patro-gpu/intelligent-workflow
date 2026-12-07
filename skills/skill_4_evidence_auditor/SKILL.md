---
name: shuzheng-evidence-auditor
description: 确定性规则裁决与证据链审计报告 Skill（/report）：脱离主工作流即可独立接收轻量指标核验证据清单（JSON / CSV）或完整状态包，执行纯确定性 classify(state) 裁决、6 条不变量核验，并生成绑定 evidence_id 的 Markdown 与可选 Word (.docx) 正式审计报告。
triggers:
  - "/report"
  - "证据裁决"
  - "生成审计报告"
  - "导出Word报告"
  - "evidence auditor"
runtime:
  python: ">=3.11 (core offline compatible with >=3.9)"
  dependencies:
    - pydantic>=2.0
    - python-docx>=1.1 (optional; built-in stdlib OOXML fallback included)
  env_vars: []
  offline_ready: true
  requires_api_key: false
---

# Skill 4: 确定性规则裁决与证据链报告（`shuzheng-evidence-auditor` / `/report`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**；支持**独立通用输入模式**（轻量 JSON / CSV 证据清单），完全不依赖团队主工作流即可单独复用。

## 1. 独立应用场景与职责边界

面向数据审校复核、商业报告质检与科研结果稳健性汇报场景，解决“证据已算出来但缺乏统一、不可篡改的裁决口径与可追溯排版报告”的问题：
- **适用场景**：将外部统计工具（Python / Excel / Stata / Skill 2）产出的核验证据整理为轻量 JSON 或 CSV 清单，一键完成相对变化率稳健性评估（`20% / 50%` 阈值）、辛普森悖论/子组反例/口径误差判定、6 条不变量检查，并输出结构化 `verdict.json`、`report.md` 及可选管理层 Word 报告（`report.docx`）。
- **职责边界**：仅行使**裁决与报告生成权**，所有终态（`verified` | `limited` | `contradicted` | `insufficient`）均由纯确定性函数 `classify(state)` 产出，严禁外部模型或人为字段覆盖硬规则。

## 2. 跨平台可执行命令模板

以下命令同时兼容 **Windows（PowerShell / CMD）** 与 **macOS / Linux**，请在仓库根目录执行：

```bash
# 1. 独立通用模式（轻量 JSON 证据清单）+ 导出 Word (.docx) 报告
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx

# 2. 独立通用模式：输出纯 JSON 裁决结论
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --json-verdict

# 3. 指定 Markdown 与 Word 报告保存路径
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --output workspace/outputs/demo_report.md --export-docx

# 4. 兼容团队主工作流完整 state_bundle.json 输入
python -m skills.skill_4_evidence_auditor.cli report --input path/to/state_bundle.json
```

## 3. 输入 / 输出契约与安全权限边界

- **输入模式（自动识别）**：
  1. **独立通用 JSON 清单**（推荐个人复用）：包含 `claim`（`raw_text`、`claim_type`、`metric`、`direction`、`target_value` 等）与 `evidences` 列表（每条含 `evidence_id`、`tool_id`、`result`、可选 `sample_size`/`scope_id`/`limitations`）及可选 `issues`；
  2. **独立通用 CSV 清单**：每行一条证据记录，包含 `claim_text`、`claim_type`、`metric`、`direction`、`target_value`、`tool_id`、`result_json` 等列；
  3. **主工作流完整包**：包含冻结契约 `claim_spec` 与 `workflow_state` 的 JSON 文件（100% 向后兼容）。
- **输出**：
  - 标准输出或 `--output` 指定的 Markdown 报告（绑定每条 `evidence_id` 与 6 条不变量审计表）；
  - `--json-verdict` 输出冻结契约 `AuditVerdict` JSON；
  - `--export-docx` 额外生成排版清晰的 `report.docx`（含审计结论摘要卡、核心证据链与分层对比表、风险与因果缺口警示、运行元信息）。
- **安全边界**：
  - 所有输出字段严禁越权注入 `final_status` 等覆盖键；
  - 导出表格内容复用 `sanitize_cell_for_export` 防公式注入；
  - 纯本地只读解析输入，无网络外传。

## 4. 最小可运行示例

### 示例 A（反证裁决：独立 JSON 清单揭露辛普森悖论并导出 Word 报告）
```bash
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --export-docx
```
预期输出要点：读取内含总体 `+48` 与分层均归 `0` 证据的独立清单，确定性裁决为 `CONTRADICTED`，输出绑定 `ev_...` 的 Markdown 报告，并在 `workspace/outputs/`（或指定输出同目录）生成 `report.docx`。

### 示例 B（JSON 裁决契约输出：供上游自动化脚本消费）
```bash
python -m skills.skill_4_evidence_auditor.cli report --input skills/skill_4_evidence_auditor/examples/standalone_evidence.json --json-verdict
```
预期输出要点：返回严格符合 `AuditVerdict` 契约的 JSON，`status` 为 `"contradicted"`，`invariants_passed` 为 `true`，`cited_evidence_ids` 完整列出所有可采纳证据 ID。
