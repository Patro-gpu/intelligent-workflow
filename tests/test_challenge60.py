import asyncio
from pathlib import Path

import pandas as pd
import pytest

from core.mcp_client import MCPToolError
from evals.challenge60 import score, prompt
from skills.skill_1_data_profiler.skill import build_default_registry
from skills.skill_2_stat_mcp.distribution import distribution
from workflows.desk import ask
from workflows.probe import Plan, execute


def test_numeric_projection_global_cut_and_multiplicity():
    df = pd.DataFrame({"y":[1,2,3,5,6,7,8,9],"x":[0,1,1,1,0,0,0,1],"z":[0]*4+[1]*4})
    stats = distribution(df, "y", "x", "z")
    assert stats["strata"][0]["high_n"] == 3
    assert stats["strata"][1]["low_mean"] == 7
    assert stats["row_multiset"] == distribution(df.iloc[::-1], "y", None)["row_multiset"]
    assert stats["row_multiset"] != distribution(pd.concat([df,df]), "y", None)["row_multiset"]
    assert distribution(pd.DataFrame({"x":["bad",float("inf")]}), "x", None)["valid"] == 0
    one = distribution(pd.DataFrame({"x":[1],"y":[0]}), "x", "y")
    assert one["sd_sample"] is None and one["pearson"] is None and one["high_mean"] is None
    with pytest.raises(ValueError):
        distribution(df,"x","y","y")


def test_live_stdio_probes_are_bounded():
    path = Path("data/fixtures/case_03_promo_confounding.csv")
    profile = build_default_registry().register_table(path)

    def call(*args, snapshot=profile.dataset_hash):
        plan = Plan(dataset_hash=snapshot, requests=[dict(tool="inspect_data",args=a) for a in args])
        return asyncio.run(execute(profile,path,None,plan))

    args = dict(target_col_id="col_04",factor_col_id="col_02",stratify_col_id="col_03")
    receipt, = call(args,args)["receipts"]
    assert receipt["result"]["valid"] == profile.row_count and "status" not in receipt
    assert len(receipt["result"]["strata"]) == 2
    with pytest.raises(ValueError):
        call(args, snapshot="0"*64)
    for key in ["path","run_id","dataset_id","final_status","filters"]:
        with pytest.raises(ValueError):
            call({key:"untrusted"})
    with pytest.raises(ValueError):
        call(dict(target_col_id="col_99"))
    with pytest.raises(ValueError):
        call(*([args]*9))
    with pytest.raises(MCPToolError):
        call(dict(factor_col_id="col_02"))
    with pytest.raises(ValueError):
        asyncio.run(ask(["../"],{}))


def test_control_prompt_and_scoring():
    key = dict(batch="test", cases={"B01":dict(reference="verified",question="题目",checks=["PRIVATE"])},
               ids={"B1":"ev_1","F1":"ev_2"})
    text = prompt("DeepSeek","A","B",key,{})
    assert "题目" in text and "PRIVATE" not in text and "回执" not in text
    a = dict(role="DeepSeek",arm="A",block="B",mode="none",batch="test",
             answers=[dict(id="B01",reason="依据",answer="insufficient",used=[])])
    b = dict(a,arm="B",mode="relay",answers=[dict(id="B01",reason="依据",answer="verified",used=["ev_1"])])
    summary = score(key,[a,b])["summary"]
    assert summary["DeepSeek"]["corrected"] == ["B01"]
    assert summary["DeepSeekB"]["cited"] == 1
    assert summary["DoubaoA"]["pending"] == ["B01"]
    for bad in [a,dict(b,arm="A"),dict(b,mode="none"),dict(b,batch="wrong"),dict(b,block="F")]:
        with pytest.raises(ValueError):
            score(key,[a,bad])
    b["answers"][0]["used"]=["ev_2"]
    with pytest.raises(ValueError):
        score(key,[b])
