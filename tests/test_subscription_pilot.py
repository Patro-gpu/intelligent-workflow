from zipfile import ZipFile

import pytest

from evals import subscription_pilot as pilot


def test_integer_reference():
    assert pilot.reference(1000, 1100, "ge", 10) == "verified"
    assert pilot.reference(1000, 1100, "gt", 10) == "contradicted"
    assert pilot.reference(1000, 1015, "round", 2) == "verified"
    assert pilot.reference(1000, 1015, "missing", 2) == "insufficient"


def test_pilot_packets_separate_answers(tmp_path, monkeypatch):
    rows = {"P01": dict(symbol="T", claim="营收同比增长至少1%。", base=100, current=103,
                        reference="PRIVATE_REFERENCE")}
    monkeypatch.setattr(pilot, "INPUT", tmp_path)
    monkeypatch.setattr(pilot, "OUT", tmp_path / "out")
    monkeypatch.setattr(pilot, "read_cases", lambda: rows)
    monkeypatch.setattr(pilot, "collect", lambda row: {"status": "TOOL_ONLY"})
    (tmp_path / "T.xlsx").write_bytes(b"test")
    pilot.build()
    monkeypatch.setattr(pilot, "collect", lambda row: pytest.fail("duplicate collection"))
    pilot.build()
    for role, order in pilot.ROLES.items():
        with ZipFile(pilot.OUT / (role + ".zip")) as z:
            assert z.testzip() is None and len(z.namelist()) == 4
            for i, arm in enumerate(order, 1):
                text = z.read(f"{i}-{arm}.txt").decode()
                assert "PRIVATE_REFERENCE" not in text and rows["P01"]["claim"] in text
                assert ("TOOL_ONLY" in text) == (arm == "B")


def test_merge_partial_and_reject_duplicates():
    private = dict(batch="demo", rows={"P01": {"reference": "verified"},
                                       "P02": {"reference": "contradicted"}})

    def packet(arm, key, value):
        return dict(batch="demo", role="Astra", arm=arm, answers=[
            dict(id=key, answer=value, reason="test")])

    packets = [packet("A", "P01", "insufficient"), packet("B", "P01", "verified"),
               packet("A", "P02", "contradicted")]
    partial = pilot.merge(private, packets)["summary"]
    assert partial["Astra-B"]["pending"] == ["P02"]
    assert partial["Gemini"]["paired"] == 0
    packets.append(packet("B", "P02", "verified"))
    result = pilot.merge(private, packets)
    assert result["summary"]["Astra"] == dict(paired=2, corrected=["P01"], harmed=["P02"])
    assert result["summary"]["Astra-B"]["false_pass"] == 1
    assert result["metadata"]["Astra-B"][0]["tokens"] is None
    for invalid in [{}, {"batch": "other"}, {"role": "other"}, {"tokens": -1}]:
        with pytest.raises(ValueError):
            pilot.merge(private, packets + [{**packets[0], **invalid}])
