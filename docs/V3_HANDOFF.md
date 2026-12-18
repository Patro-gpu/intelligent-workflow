# 数证 Audit V3 盲测交接

这轮想测的是，同一位强模型在已有表格分析工具时，额外使用数证能否减少错误通过，以及需要多付多少时间和 Token。请先做离线冒烟测试，确认预算后再用自己的模型账号。不要发送密钥、.env、原始行、聊天记录或付费链接。

## 离线准备

在包含 pyproject.toml 的仓库根目录运行。随包提供的 v3.patch 基于 fc6168a。若已在含 V3 代码的分支，跳过补丁步骤。

```bash
git apply --check v3.patch && git apply v3.patch
python3.12 -m venv .venv-v3
source .venv-v3/bin/activate
python -m pip install -e .
export MOCK_MODE=true
pytest -q tests/test_v3_semantics.py
```

安装依赖需要软件源。验证过程使用本地 stdio MCP。Windows 可用 Python 3.12 和 .venv-v3/Scripts/Activate.ps1。运行时请将公开表格放在 workspace/inputs/ 下。下面的冒烟测试只用合成样例，不计入正式成绩。

```bash
python - <<'PY'
from pathlib import Path
from skills.skill_1_data_profiler.skill import inspect_dataset
from workflows.cli import main
import json

file = "data/fixtures/case_02_denominator_error.csv"
profile = inspect_dataset(file)["profile"]
claim = "本期商户总营收较基期增长了50%。"
plan = dict(dataset_hash=profile["dataset_hash"], raw_text=claim,
            base_col_id="col_02", current_col_id="col_03")
main(["audit", "--data", file, "--claim", claim,
      "--host-plan", json.dumps(plan), "--json-verdict"])
PY
```

正式测试时，先用 `python -m skills.skill_1_data_profiler.cli inspect --data workspace/inputs/demo.xlsx --sheet Revenue` 在本地获取 profile。只向模型提供经核对的业务字段说明、列 ID、数据集哈希和原句。模型提出 plan，执行端单独传入用户原句、表格、工作表和可信字典。两次操作必须选同一工作表。请勿开启 --live 或终裁。宿主会话本身可能收费，脚本不会额外请求模型。

支持两种列绑定。第一种可核验营收增长率、单行转化率的百分点变化。可用列名配对见 core/claim_semantics.py。第二种用 group_col_id 与 target_col_id 替代两个期间 ID，例如“线上组的平均订单量低于线下组。”，需有两个可核对的标签和 orders 或订单量列。匿名二元 group 必须从原始字典提供可信映射，例如 `--context 'group:1=工作日,0=非工作日'`。用户未给映射时禁止模型猜测。超出范围记录不支持或证据不足。约数按原句小数位四舍五入。仅支持全表口径，当前不做跨表、任意时间窗和因果识别。

## 同伴负责的盲测

1. 用至少 10 份此前没测过的真实公开业务表格，标出来源网址、发布日期、表格位置、原始文件摘要、转换过程和单位。至少包含不同来源的 Excel。排除已见的 UCI 租车数据及苹果、微软、Alphabet、亚马逊、Meta、特斯拉、可口可乐、Uber、Airbnb、麦当劳这批营收回放。保留缺失、干扰列和非标准字段。若由披露数据整理成 Excel，要标注为转录表。
2. 每表预先写一真一假两条业务判断，另留至少两道信息不足题。先用独立表格公式和人工复核写好答案、分母、舍入规则及证据位置。对答案文件计算 SHA-256 后封存。推理时不给模型看答案、前次输出或回归脚本。不得按成绩换题。先跑两张表估算成本，预算不足时保留未运行标记。
3. 同一模型版本、推理档位、表格、问题、数据字典、工具权限和预算，分别在全新会话运行 A（模型与常用表格工具）和 B（同样工具加数证宿主模式）。随机交叉先后。模型可独立分析，B 单独保留数证裁决和模型最终判断，记录分歧。不能将宿主解释写回审计裁决。分别测试开源、闭源时按模型分表统计。若只有一款，仅报告该款。
4. 统一提示词可用“请核验本条商业判断。返回 verified、contradicted、limited 或 insufficient 之一，说明分母、计算结果、依据和不确定性。证据不足请明确指出。” B 追加“可调用数证，记录原始裁决与证据 ID。保留独立意见。” 若模型未使用数证请照实记录。不要把 A 限制为口算。
5. 返回 results.csv、独立 answers.csv、sources.csv、提示词和脱敏的 verdict.json、trace.json。results 每题每模型每组一行，失败和不支持也保留。缺失开销写 NA，计入所有付费轮次、重试、工具回填与推理开销，按供应商账单口径避免重复相加。不要把 Mock 估算当作实际用量。
6. 分开统计同题由错变对和由对变错、全部题准确率、假题中被 verified 的比例、证据不足率、总 Token、耗时和费用。幻觉单独人工核查无来源数字或虚构证据。小样本只报告计数及分母，不作普遍优势结论。收到结果后交回原对话做逐题复核。

## 可直接发给同伴

请协助做独立的强模型 A/B 盲测。先看这份说明，先跑本地测试。费用由你自己控制，先做两张新表估算，再决定是否扩到十张。请把结果、参考答案与数据出处按模板打包发回，保留所有失败样本。无需共享 API Key。
