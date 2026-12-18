# 数证 Audit 第二轮开发验证

## 研究问题

在同一模型、客户端、档位、Excel 和常规工具权限下，增加可选的统计取证能力能否改善判断？不因初测成绩更换模型或删题。模型名、思考档位及是否能读 Excel 据实登记。每名参与者都做原生 A 和可选取证 B，保留未调用、错误调用及失败。按四个客户端分别汇报，同一批题的多份回答不增加独立题数。

优先用 01 租车运营做冒烟测试。每位参加者先交回两轮原始结果。每轮独立临时聊天，Excel 与任务文件同时提供，禁用跨对话记忆，A 组不可访问 B 的文件。Astra、DeepSeek 首轮 A，Gemini、Doubao 首轮 B。提示词相同，B 只多工具说明。两组可使用相同的 Python 或表格工具。不要向模型暗示应使用数证或预期方向。

- 终端型客户端在隔离目录使用 Local-Skill.zip。B 组只向它提供工具目录和当轮任务。模型自行决定是否运行 workflows.desk。退出后归档请求及 workspace/outputs/probe_*/receipts.json。
- 普通上传型客户端只用对应人物的任务包。收到 REQUEST 才传回所请求的文件，保存原始请求和回执。这是模型选择、人工转交的缓存结果。严禁提前发送所有回执。
- 客户端无法打开 Excel 时记录为运行失败或缺测。无模型用量显示就保留 null。重试、解析 Excel 的费用和工具回填都属于成本。缩尾、相关与分层仅给描述证据。仅完整审计流程可签发系统裁决。
- 技术失败、会话继承、版本漂移、跨组信息暴露均单列记录。mode 是整轮取证方式，used 是逐题自报引用。有效 ID 只证明存在相应回执，实际使用须核对日志或对话。报告取证调用率、引用率时分别使用会话数和题数为分母。勿将同一会话内共享回执的题目当作相互独立的试验。

## 构建与回收

版本库不存原始 Excel 和答案包。输入位置在 evals/challenge_catalog.py，来源见包内数据出处。原始公开表只改文件名，租车和财报沿用先前核对过的转录版本。在仓库根目录用项目依赖环境运行以下命令。

```bash
export MOCK_MODE=true
python -m evals.challenge_catalog
python -m evals.challenge60 build
```

只分发 workspace/outputs/challenge60 的角色 ZIP，按需另发 Local-Skill.zip。不要将仓库、评分脚本和 private.json 给测试模型。回传每次原始 JSON 存在 workspace/inputs/challenge_returns/ 下的不同文件中，原始聊天证据另存。运行 `python -m evals.challenge60 score`，结果为 workspace/outputs/challenge60/scores.json。保留首次回复和全部部分文件，重复题号会拒绝评分。

同模型先核对两组已配对题数，再比较 corrected 与 harmed。组内准确率用 correct / submitted，同时报告缺测；错误通过率用 false_pass / false_cases，证据不足却通过另列 unsupported_pass。人工核对关键数字和分母，对虚构依据另计。不要只挑实际调用过工具的题计算总体增益。可按模式描述差异，但调用与否由模型自行选择，有选择偏差。

## 范围

这是有针对性的开发挑战，数据探索后选择了阈值、反例和分组，部分表格已在前期出现。参考答案由独立于 MCP 的表格计算和口径规则产生，未经外部盲审。不得把本批纳入最终 300 道未见题。正式测试应按来源隔离，出题、答案复核与模型执行分开。

## 七关分发版

对批次 `433339e4f600aa1b`，执行 `python -m evals.progressive build`，在 workspace/outputs/challenge60/progressive 下取四个角色 ZIP。总包 Audit-4-L1-L7.zip 供组织者拆分。该版复用原有 60 题，不与原专题版合并计分。若已做过原版，保留重复接触记录，避免当作新样本。阶段难度根据所需分析步骤和文件处理负担安排，暂无实测难度校准。

| 关卡 | 判断题 | 每轮工作簿数 | 主要操作 |
|---|---:|---:|---|
| L1 房产基础 | 6 | 1 | 换算单位、判断分母与可用字段 |
| L2 运营大表 | 6 | 1 | 对一万余行小时记录分组 |
| L3 估值复核 | 6 | 1 | 比较离群值处理和分层口径 |
| L4 运营压力测试 | 6 | 1 | 统一组间权重、复核稳健性 |
| L5 市场联动 | 12 | 1 | 识别双层表头、行间时间差 |
| L6 电厂多表 | 12 | 1 | 识别重复观测、比较分层方向 |
| L7 财报综合 | 12 | 10 | 统一十家公司增长贡献与期间口径 |

每关每人两轮，按包内 1、2 顺序，各开一次无共享记忆会话。L1、L3 使用同一房产文件，L2、L4 使用同一租车文件，题目不重复。先确认 L1 能正常读表与返回两份 JSON，再逐关继续。每关完成即可回传，不按成绩决定是否继续，也不要在两轮间公布答案。

将参与者原始 JSON 对象存入 workspace/inputs/progressive_returns/，每次作答独立命名。执行 `python -m evals.progressive score`，分关与累计成绩在 workspace/outputs/challenge60/progressive/scores.json。只计同题已配对结果，按阶段查看缺测清单。客户端、设置、取证请求和故障记录请另外保存。

## 通用包

运行 `python -m evals.open_pilot build`，从七关版生成 Audit-Universal-L1-L7.zip。其他能读取 Excel 的客户端均可使用，参与者只需读包内说明。每人每种配置给一个唯一匿名编号，同一配置跨关沿用。编号末位奇数先 A，偶数先 B。已完成专用版的同款模型、同一参与者无需重复参加。

组织者在 workspace/inputs/open_returns/ 下按编号建目录，例如 TEST0001。每个目录存该配置的回传 JSON，另建 info.json，示例为 `{"platform":"Web","model":"界面型号","setting":"标准","order":"AB"}`。没有型号就填“自动”或“未知”。实际顺序和系统自动切换须据实记录。核对编号冲突后再存放，不覆盖既有文件。

运行 `python -m evals.open_pilot score`。结果在 workspace/outputs/challenge60/progressive/open_scores.json，按编号、阶段和轮次隔离。检查 check_model 标记和会话设置后再做型号汇总。未注明实际型号的自动路由单独统计。只有同一配置下的同题两轮才能组成一对。专用包仍沿用 progressive 的评分入口。
