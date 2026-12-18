"""Real stdio and isolated per-ticket replay, with synthetic workbook data."""
from concurrent.futures import ThreadPoolExecutor
import os
import tempfile
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from workflows import blind_probe as blind, probe

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Local WorkBuddy file locking uses flock")


@pytest.fixture
def task(tmp_path, monkeypatch):
    # Use real configured input roots, but keep all test results in pytest's sandbox.
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(blind, "OUTPUT", tmp_path / "workspace/outputs")
    monkeypatch.setattr(probe, "REPO_ROOT", tmp_path)
    inputs = blind.REPO_ROOT / "workspace/inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=inputs) as tmp:
        path = inputs / os.path.basename(tmp) / "test.xlsx"
        def issue(rows, metrics=None):
            book = Workbook()
            sheet = book.active
            sheet.append(["amount", "group", "area"])
            for row in rows:
                sheet.append(row)
            book.save(path)
            pair = ("amount", "group")
            return blind.issue(path, "Sheet", [pair, pair, pair + ("area",)], "Review", "test", metrics=metrics)
        yield issue


ROWS = [(1, 0, 1), (2, 1, 1), (2, 0, 2), (4, 1, 2), (5, 1, 2)]


def test_concurrent_requests_one_ledger_and_no_cross_task_reuse(task):
    first, package = task(ROWS)
    other, _ = task(ROWS)
    with ZipFile(package) as archive:
        assert archive.namelist() == ["TASK.txt", "data.xlsx"]
        assert other not in archive.read("TASK.txt").decode()
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(blind.retrieve, [first, first])
    assert a["run"] == b["run"] and a["reused"] != b["reused"]
    ledger = blind.OUTPUT / a["run"] / "evidence_ledger.jsonl"
    assert len(ledger.read_text().splitlines()) == 2
    assert len(list(blind.OUTPUT.glob("probe_*"))) == 1
    r, s = a["receipts"]
    assert r["result"]["treated_over_control"] == pytest.approx((11/3)/1.5, abs=1e-14)
    assert s["result"]["equal_weight_treated_minus_control"] == 1.75
    assert blind.retrieve(other)["run"] != a["run"]
    cache = blind._session(first) / "packet.json"
    original = cache.read_bytes()
    cache.write_bytes((blind._session(other) / "packet.json").read_bytes())
    with pytest.raises(ValueError):
        blind.retrieve(first)
    cache.write_bytes(original)
    ledger.write_text("")
    with pytest.raises(ValueError):
        blind.retrieve(first)


def test_missing_comparison_is_not_zero(task):
    ticket, _ = task([(0, 0, 1), (1, 1, 1), (3, 1, 2)])
    a, b = blind.retrieve(ticket)["receipts"]
    assert a["result"]["treated_over_control"] is None
    assert b["result"]["equal_weight_treated_minus_control"] is None
    assert b["limitations"]


def test_reject_unissued_or_replaced_data(task):
    code, package = task(ROWS)
    with pytest.raises(ValueError):
        blind.retrieve("../" + code)
    snapshot = blind._session(code) / "input/data.xlsx"
    content = snapshot.read_bytes()
    snapshot.write_bytes(content + b"!")
    with pytest.raises(ValueError):
        blind.retrieve(code)
    snapshot.write_bytes(content)
    package.write_bytes(b"other")
    with pytest.raises(ValueError):
        blind.retrieve(code)
    assert not list(blind.OUTPUT.glob("probe_*"))

def test_distinguish_median_from_mean(task):
    with pytest.raises(ValueError):
        task(ROWS, ["mean"])
    with pytest.raises(ValueError):
        task(ROWS, ["median", "sum", "mean"])
    ticket, _ = task(ROWS, ["mean", "median", "mean"])
    a, b, _ = blind.retrieve(ticket)["receipts"]
    assert a["id"] != b["id"]
    assert b["result"]["metric"] == "median"
    assert b["result"]["treated_stat"] == 4
    assert b["result"]["control_stat"] == 1.5
