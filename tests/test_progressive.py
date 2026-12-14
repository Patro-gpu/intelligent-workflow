import pytest

from evals.progressive import SOURCE, stages, build_key, evaluate


def test_progressive_pairing():
    ids = [item for _, _, group, _ in stages().values() for item in group]
    assert len(set(ids)) == len(ids) == 60
    key = dict(batch=SOURCE, cases={i:dict(reference="verified") for i in ids}, ids={})
    a = dict(batch=build_key(key)["batch"], role="DeepSeek", block="E", arm="A", stage="L1",
             answers=[dict(id=ids[0], answer="verified", used=[], reason="test")], mode="none")
    b = dict(a, arm="B")
    result = evaluate(key, [a,b])
    assert result["summary"]["DeepSeek"]["paired"] == 1
    assert len(result["stages"]["L1"]["DeepSeekA"]["pending"]) == 5
    assert result["stages"]["L3"]["DeepSeek"]["paired"] == 0
    for invalid in [a, dict(b, batch=SOURCE), dict(b, stage="L3"), dict(b,answers=[])]:
        with pytest.raises(ValueError):
            evaluate(key, [a,invalid])
