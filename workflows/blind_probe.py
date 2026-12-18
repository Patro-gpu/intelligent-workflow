"""One issued workbook per WorkBuddy task. No path, code or query from the host."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import time
from zipfile import ZipFile, ZIP_DEFLATED

from core.schema import DatasetProfile, EvidenceRecord, canonical_json
from core.security import sandbox_root, resolve_safe_path
from skills.skill_1_data_profiler.skill import REPO_ROOT, build_default_registry
from workflows import probe

OUTPUT = REPO_ROOT / "workspace/outputs"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _session(ticket):
    if not re.fullmatch(r"[0-9a-f]{32}", ticket):
        raise ValueError("Invalid task")
    return sandbox_root(OUTPUT / "blind-tasks" / digest(ticket.encode()))


def _read(path, limit=1024 * 1024):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid task file")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Task file too large")
    return data


def _write(path, data):
    with path.open("x", encoding="utf8") as stream:
        stream.write(canonical_json(data))


def issue(workbook: Path, sheet: str, queries, task: str, label: str, *, metrics=None):
    """Organizer only. Issue a new ZIP and a sealed input snapshot, never an answer."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", label):
        raise ValueError("Invalid label")
    path = resolve_safe_path(workbook, [REPO_ROOT / "workspace/inputs"])
    if path.suffix.lower() != ".xlsx" or not sheet:
        raise ValueError("Expected workbook and sheet")
    registry = build_default_registry()
    profile = registry.register_table(path, sheet_name=sheet)
    data = _read(path, registry.max_file_size_bytes)
    identity = b"shuzheng:xlsx-sheet:v1\0" + hashlib.sha256(data).digest() + sheet.encode()
    if digest(identity) != profile.dataset_hash:
        raise ValueError("Input changed")
    keys = ("target_col_id", "group_col_id", "stratify_col_id")
    requests = []
    queries = list(queries)
    metrics = ["mean"] * len(queries) if metrics is None else metrics
    for query, metric in zip(queries, metrics, strict=True):
        if metric not in ("mean", "median"):
            raise ValueError("Unsupported comparison metric")
        if len(query) not in (2, 3):
            raise ValueError("Expected target, group and optional stratum")
        args = {"metric": metric}
        for key, name in zip(keys, query):
            col, = [c for c in profile.columns if c.raw_name_hash == digest(name.encode())]
            args[key] = col.col_id
        requests.append(dict(tool="group_compare", args=args))
    plan = probe.Plan(dataset_hash=profile.dataset_hash, requests=requests)
    folder = sandbox_root(OUTPUT / ("delivery-" + secrets.token_hex(12)))
    folder.mkdir(mode=0o700, parents=True)
    package = folder / (label + ".zip")
    binding = dict(sheet=sheet, profile=profile.model_dump(mode="json"), plan=plan.model_dump(mode="json"),
                   workbook_sha256=digest(data), package=package.relative_to(OUTPUT).as_posix(),
                   task_sha256=digest(task.encode()))
    ticket = digest(canonical_json(binding).encode())[:32]
    home = _session(ticket)
    home.mkdir(mode=0o700, parents=True)
    inputs = home / "input"
    inputs.mkdir(mode=0o700)
    (inputs / "data.xlsx").write_bytes(data)
    with ZipFile(package, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr("TASK.txt", f"task_id={ticket}\n{task}")
        archive.writestr("data.xlsx", data)
    _write(home / "manifest.json", dict(binding=binding, package_sha256=digest(package.read_bytes())))
    return ticket, package


def _verify(packet, home, profile):
    run = packet["run"]
    if (not re.fullmatch(r"probe_[0-9a-f]{32}", run) or packet["task_hash"] != home.name
            or packet["dataset_hash"] != profile.dataset_hash):
        raise ValueError("Mismatched task")
    folder = sandbox_root(OUTPUT / run)
    trace = json.loads(_read(folder / "workbuddy.json"))
    if (trace["run"] != run or trace["task_hash"] != home.name
            or trace["packet_hash"] != digest(canonical_json(packet).encode())):
        raise ValueError("Invalid binding")
    rows = _read(folder / "evidence_ledger.jsonl").splitlines()
    if not rows or len(rows) != len(packet["receipts"]):
        raise ValueError("Incomplete evidence")
    for line, receipt in zip(rows, packet["receipts"]):
        ev = EvidenceRecord.model_validate_json(line)
        if (ev.claim_id != run or ev.dataset_hash != profile.dataset_hash
                or ev.evidence_id != receipt["id"] or ev.tool_id != "group_compare"
                or ev.execution_status != "ok" or ev.result != receipt["result"]
                or ev.result_hash != digest(canonical_json(ev.result).encode())):
            raise ValueError("Invalid ledger")


def retrieve(ticket):
    """Serialize concurrent host/agent requests. Never reuse another task's result."""
    import fcntl  # WorkBuddy on macOS
    start = time.monotonic()
    home = _session(ticket)
    issued = json.loads(_read(home / "manifest.json"))
    manifest = issued["binding"]
    if digest(canonical_json(manifest).encode())[:32] != ticket:
        raise ValueError("Unexpected task")
    profile = DatasetProfile.model_validate(manifest["profile"])
    plan = probe.Plan.model_validate(manifest["plan"])
    if not re.fullmatch(r"delivery-[a-f0-9]{24}/[a-zA-Z0-9_-]{1,40}\.zip", manifest["package"]):
        raise ValueError("Unexpected package")
    package = sandbox_root(OUTPUT / manifest["package"])
    path = sandbox_root(home / "input") / "data.xlsx"
    if (digest(_read(package, 12 << 20)) != issued["package_sha256"]
            or digest(_read(path, 10 << 20)) != manifest["workbook_sha256"]):
        raise ValueError("Snapshot changed")
    with os.fdopen(os.open(home / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache = home / "packet.json"
        reused = cache.exists()
        if reused:
            packet = json.loads(_read(cache))
        else:
            # A crashed or partially written run requires a fresh ticket.
            (home / "started").touch(exist_ok=False)
            packet = asyncio.run(probe.execute(profile, path, manifest["sheet"], plan, scoped_means=True))
            packet.update(task_hash=home.name, rows=profile.row_count, sheet=manifest["sheet"],
                          columns={c.col_id: c.sanitized_name for c in profile.columns},
                          warnings=profile.quality_warnings, bridge_seconds=round(time.monotonic()-start, 3))
            trace = dict(source="shuzheng-excel-audit", timestamp=time.time(),
                         evidence=[r["id"] for r in packet["receipts"]],
                         packet_hash=digest(canonical_json(packet).encode()))
            trace.update({k: packet[k] for k in ("run", "dataset_hash", "task_hash", "rows", "bridge_seconds")})
            _write(sandbox_root(OUTPUT / packet["run"]) / "workbuddy.json", trace)
            _write(cache, packet)
        _verify(packet, home, profile)
        with os.fdopen(os.open(home / "calls.jsonl", os.O_APPEND | os.O_WRONLY | os.O_CREAT |
                               os.O_NOFOLLOW, 0o600), "a") as log:
            log.write(canonical_json(dict(run=packet["run"], reused=reused, time=time.time())) + "\n")
        return dict(packet, reused=reused)


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--ticket", required=True)
    args = parser.parse_args()
    try:
        print(canonical_json(retrieve(args.ticket)))
    except Exception:
        parser.exit(1, "No verified task receipt. Check task ID or request a fresh package.\n")


if __name__ == "__main__":
    main()
