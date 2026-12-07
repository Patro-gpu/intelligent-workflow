---
name: shuzheng-evidence-auditor
description: >-
  确定性规则裁决与证据链审计报告 Skill（/report）：脱离主工作流即可独立接收轻量指标核验证据清单（JSON / CSV）
  或完整状态包，执行纯确定性 classify(state) 裁决、6 条不变量核验，并生成绑定 evidence_id 的 Markdown 与可选 Word (.docx) 审计报告。
  当用户需要基于已有统计证据清单生成确定性审计裁决、核验报告或导出 Word 报告（/report / evidence auditor）时使用；
  不要用于原始表格体检、统计重算或无证据支持的开放式闲聊。
license: MIT
compatibility: >-
  Python >=3.11 (offline CLI compatible with >=3.9); requires pydantic>=2.0;
  optional python-docx>=1.1 (built-in stdlib OOXML fallback included).
metadata:
  author: "Shuzheng Audit Team"
  version: "1.0.0"
  command: "/report"
  offline_ready: "true"
  requires_api_key: "false"
---

# Skill 4: 确定性规则裁决与证据链报告（`shuzheng-evidence-auditor` / `/report`）

> **离线可用声明**：本 Skill 完全离线运行，**无需任何大模型 API Key 或外网连接**；支持轻量 JSON / CSV 独立通用输入，不依赖团队主工作流即可单独复用。

## 1. 适用范围与职责边界

- **适用场景**：将外部统计工具（Python / Excel / Stata / Skill 2）产出的核验证据整理为轻量 JSON 或 CSV 清单（参见 `examples/standalone_evidence.json`），一键完成稳健性评估（`20% / 50%` 阈值）、辛普森悖论/子组反例/口径误差判定、6 条不变量检查，并输出 `verdict.json`、`report.md` 及可选 `report.docx`。
- **不做什么**：仅行使**裁决与报告生成权**，所有终态（`verified | limited | contradicted | insufficient`）均由纯确定性函数 `classify(state)` 产出，严禁模型或外部字段覆盖硬规则。

## 2. 跨平台可执行命令（兼容 Windows / macOS / Linux）

安装项目后（`pip install -e .`）可在**任意工作目录**直接调用：

```bash
# 1. 独立通用模式（轻量 JSON 证据清单）+ 导出 Word (.docx) 报告
shuzheng-report report --input .agents/skills/shuzheng-evidence-auditor/examples/standalone_evidence.json --export-docx

# 2. 输出纯 JSON 裁决契约（供上游脚本消费）
shuzheng-report report --input .agents/skills/shuzheng-evidence-auditor/examples/standalone_evidence.json --json-verdict

# 3. 指定输出路径（相对 workspace/outputs 沙箱目录；也支持 python -m skills.skill_4_evidence_auditor.cli）
python -m skills.skill_4_evidence_auditor.cli report --input .agents/skills/shuzheng-evidence-auditor/examples/standalone_evidence.json --output demo/report.md --export-docx
```

## 3. 输入 / 输出契约与安全权限边界

- **输入模式（自动识别）**：
  1. 独立通用 JSON 清单（含 `claim`、`evidences` 及可选 `issues`，见 `examples/standalone_evidence.json`）；
  2. 独立通用 CSV 清单（每行一条证据，含 `claim_text`、`claim_type`、`metric`、`direction`、`tool_id`、`result_json`）；
  3. 主工作流完整状态包（`{claim_spec, workflow_state}` JSON，100% 向后兼容）。
- **输出**：绑定 `evidence_id` 与 6 不变量表的 Markdown 报告、`--json-verdict` 对应的 `AuditVerdict` JSON，以及 `--export-docx` 导出的正式 Word 报告。
- **安全边界**：严禁越权注入 `final_status` 覆盖硬规则；输出路径受 `workspace/outputs` 沙箱约束防路径穿越；导出表格复用防公式注入转义；纯本地只读运行。

## 4. 最小可运行示例

- **反证裁决**：输入 `examples/standalone_evidence.json`（总体 `+48`、分层均归 `0`），确定性裁决为 `CONTRADICTED`，生成绑定 `ev_standalone_stratified` 的 Markdown 与 `report.docx`。
- **路径穿越拦截**：传入 `--output ../outside/report.md` 立即抛出 `SecurityError`，不创建越权目录。
