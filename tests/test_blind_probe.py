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


def test_cross_session_id_reuse_invalidates_and_blocks_subsequent_calls(task):
    ticket, _ = task(ROWS)
    first = blind.retrieve(ticket, session_id="wb-session-A")
    assert first["reused"] is False
    same = blind.retrieve(ticket, session_id="wb-session-A")
    assert same["run"] == first["run"] and same["reused"] is True
    # A new WorkBuddy session attempting to reuse the same ticket must fail and invalidate it.
    with pytest.raises(ValueError, match="Cross-session"):
        blind.retrieve(ticket, session_id="wb-session-B")
    home = blind._session(ticket)
    assert (home / "invalidated.json").is_file()
    # Once invalidated, even the original session can no longer reuse the ticket.
    with pytest.raises(ValueError, match="invalidated"):
        blind.retrieve(ticket, session_id="wb-session-A")
    assert len(list(blind.OUTPUT.glob("probe_*"))) == 1


def test_cross_session_cwd_and_expired_window_without_session_id(task):
    ticket_cwd, _ = task(ROWS)
    first = blind.retrieve(ticket_cwd, caller_cwd="/WorkBuddy/2026-12-18-17-45-49")
    assert first["reused"] is False
    # Same caller_cwd within window still deduplicates.
    same = blind.retrieve(ticket_cwd, caller_cwd="/WorkBuddy/2026-12-18-17-45-49")
    assert same["reused"] is True and same["run"] == first["run"]
    # Different session directory invalidates the ticket.
    with pytest.raises(ValueError, match="working directory"):
        blind.retrieve(ticket_cwd, caller_cwd="/WorkBuddy/2026-12-18-17-55-00")
    assert (blind._session(ticket_cwd) / "invalidated.json").is_file()

    # Even with identical cwd and no session_id, an expired reuse window invalidates sequential reuse,
    # whereas truly overlapping concurrent requests still share one ledger.
    ticket_win, _ = task(ROWS)
    with ThreadPoolExecutor(max_workers=2) as pool:
        c1, c2 = pool.map(
            lambda _: blind.retrieve(ticket_win, caller_cwd="/same", reuse_window_seconds=0.0),
            [0, 1],
        )
    assert c1["run"] == c2["run"] and c1["reused"] != c2["reused"]
    with pytest.raises(ValueError, match="Reuse window expired"):
        blind.retrieve(ticket_win, caller_cwd="/same", reuse_window_seconds=0.0)
    assert (blind._session(ticket_win) / "invalidated.json").is_file()


def test_offline_session_audit_classifies_statuses(task, tmp_path):
    import json
    from workbuddy.audit_sessions import audit_issued_tasks

    t_ok, p_ok = task(ROWS)
    blind.retrieve(t_ok, session_id="sess-ok")

    t_untrig, p_untrig = task(ROWS)
    t_cross, p_cross = task(ROWS)
    blind.retrieve(t_cross, session_id="sess-1")

    t_inv, p_inv = task(ROWS)
    blind.retrieve(t_inv, session_id="sess-orig")
    with pytest.raises(ValueError):
        blind.retrieve(t_inv, session_id="sess-other")

    t_dup, p_dup = task(ROWS)
    blind.retrieve(t_dup, session_id="sess-dup")

    index_path = tmp_path / "issued.json"
    index_path.write_text(json.dumps({
        "ok": {"package": str(p_ok), "task_hash": blind.digest(t_ok.encode())},
        "untrig": {"package": str(p_untrig), "task_hash": blind.digest(t_untrig.encode())},
        "cross": {"package": str(p_cross), "task_hash": blind.digest(t_cross.encode())},
        "inv": {"package": str(p_inv), "task_hash": blind.digest(t_inv.encode())},
        "dup": {"package": str(p_dup), "task_hash": blind.digest(t_dup.encode())},
    }), encoding="utf-8")

    # Simulate WorkBuddy project logs for untriggered builtin agent, cross-session reuse, and duplicate compute.
    proj = tmp_path / "wb_projects"
    s_untrig = proj / "run-untrig" / "sess-untrig.jsonl"
    s_untrig.parent.mkdir(parents=True)
    s_untrig.write_text("\n".join([
        json.dumps({"type": "function_call", "sessionId": "sess-untrig", "name": "Bash",
                    "arguments": json.dumps({"command": f"unzip {p_untrig.parent.name}/{p_untrig.name}"})}),
        json.dumps({"type": "function_call", "sessionId": "sess-untrig", "name": "Skill",
                    "arguments": json.dumps({"skill": "workbuddy-sheetagent"})}),
    ]) + "\n", encoding="utf-8")

    for sid in ("sess-c1", "sess-c2"):
        f = proj / sid / f"{sid}.jsonl"
        f.parent.mkdir(parents=True)
        f.write_text(json.dumps({
            "type": "function_call", "sessionId": sid, "name": "Bash",
            "arguments": json.dumps({"command": f"~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket {t_cross}"}),
        }) + "\n", encoding="utf-8")

    s_dup = proj / "run-dup" / "sess-dup.jsonl"
    s_dup.parent.mkdir(parents=True)
    s_dup.write_text("\n".join([
        json.dumps({"type": "function_call", "sessionId": "sess-dup", "name": "Bash",
                    "arguments": json.dumps({"command": f"~/.workbuddy/skills/shuzheng-excel-audit/scripts/ticket {t_dup}"})}),
        json.dumps({"type": "function_call", "sessionId": "sess-dup", "name": "mcp__sheetagent__calculate_formula",
                    "arguments": json.dumps({"formula": "=AVERAGE(A2:A6)"})}),
    ]) + "\n", encoding="utf-8")

    report = audit_issued_tasks([index_path], output_root=blind.OUTPUT, projects_dir=proj)
    statuses = {row["name"]: row["status"] for row in report["tasks"]}
    assert statuses == {
        "ok": "verified_first_run",
        "untrig": "untriggered_builtin_agent",
        "cross": "cross_session_reused",
        "inv": "invalidated",
        "dup": "duplicate_computation",
    }
