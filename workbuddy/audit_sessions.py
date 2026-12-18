"""Strictly read-only offline auditor for WorkBuddy blind-probe tickets and session logs.

Never executes `ticket`, never modifies task directories or ledgers, and strictly skips
reasoning/thinking blocks, unrelated sessions, and credential fields.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Iterable

from core.schema import DatasetProfile, EvidenceRecord, canonical_json
from workflows import blind_probe, probe

_SKIP_KEYS = frozenset({
    "thinking",
    "reasoning",
    "reasoning_content",
    "thought",
    "signature",
    "api_key",
    "token",
    "authorization",
    "cookie",
    "secret",
})
_TICKET_RE = re.compile(r"\b([0-9a-f]{32})\b")


def _sha256_file(path: Path, limit: int = 12 << 20) -> str:
    data = blind_probe._read(path, limit)
    return hashlib.sha256(data).hexdigest()


def _verify_ledger_readonly(packet: dict[str, Any], home: Path, profile: DatasetProfile, output_root: Path) -> list[str]:
    errors: list[str] = []
    run = packet.get("run", "")
    if (not re.fullmatch(r"probe_[0-9a-f]{32}", str(run))
            or packet.get("task_hash") != home.name
            or packet.get("dataset_hash") != profile.dataset_hash):
        errors.append("packet_task_or_dataset_mismatch")
        return errors
    folder = output_root / run
    wb_path = folder / "workbuddy.json"
    ledger_path = folder / "evidence_ledger.jsonl"
    if not wb_path.is_file() or not ledger_path.is_file():
        errors.append("missing_workbuddy_or_ledger")
        return errors
    trace = json.loads(blind_probe._read(wb_path))
    if (trace.get("run") != run or trace.get("task_hash") != home.name
            or trace.get("packet_hash") != blind_probe.digest(canonical_json(packet).encode())):
        errors.append("workbuddy_trace_hash_mismatch")
    rows = [r for r in blind_probe._read(ledger_path).splitlines() if r.strip()]
    receipts = packet.get("receipts", [])
    if not rows or len(rows) != len(receipts):
        errors.append("ledger_length_mismatch")
        return errors
    for line, receipt in zip(rows, receipts):
        ev = EvidenceRecord.model_validate_json(line)
        if (ev.claim_id != run or ev.dataset_hash != profile.dataset_hash
                or ev.evidence_id != receipt.get("id")
                or ev.tool_id != receipt.get("tool")
                or ev.execution_status != "ok"
                or probe.project_receipt_result(ev.result) != receipt.get("result")
                or ev.result_hash != blind_probe.digest(canonical_json(ev.result).encode())):
            errors.append(f"ledger_record_mismatch:{receipt.get('id')}")
    return errors


def _scan_session_file(path: Path, target_tokens: set[str]) -> dict[str, Any] | None:
    """Inspect one WorkBuddy session/subagent JSONL file strictly for tool routing metadata."""
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    matched = [tok for tok in target_tokens if tok in raw_text]
    if not matched:
        return None

    session_id = None
    skills_called: list[str] = []
    ticket_exec_ids: list[str] = []
    ticket_inspect_ids: list[str] = []
    ticket_call_errors_by_id: dict[str, int] = {}
    sheetagent_calls = 0
    ticket_call_id_map: dict[str, str] = {}
    referenced_tokens: set[str] = set()

    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue
        if session_id is None and isinstance(obj.get("sessionId"), str):
            session_id = obj["sessionId"]

        ev_type = obj.get("type")
        if ev_type in ("reasoning", "thinking"):
            continue
        if ev_type == "message":
            msg_text = str(obj.get("content", ""))
            for tok in matched:
                if tok in msg_text:
                    referenced_tokens.add(tok)
        elif ev_type == "function_call":
            name = str(obj.get("name", ""))
            raw_args = obj.get("arguments") or ""
            args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False)
            for tok in matched:
                if tok in args_str:
                    referenced_tokens.add(tok)
            if name == "Skill":
                try:
                    parsed = json.loads(args_str) if isinstance(raw_args, str) else raw_args
                    if isinstance(parsed, dict) and parsed.get("skill"):
                        skills_called.append(str(parsed["skill"]))
                except Exception:
                    pass
            elif name == "Bash" and "shuzheng-excel-audit/scripts/ticket" in args_str:
                call_id = obj.get("callId")
                found_ids = _TICKET_RE.findall(args_str)
                is_inspect_only = "--inspect" in args_str and "--plan" not in args_str
                for tid in found_ids:
                    if is_inspect_only:
                        ticket_inspect_ids.append(tid)
                    else:
                        ticket_exec_ids.append(tid)
                    if isinstance(call_id, str):
                        ticket_call_id_map[call_id] = tid
            elif name.startswith("mcp__sheetagent__"):
                sheetagent_calls += 1
        elif ev_type == "function_call_result":
            call_id = obj.get("callId")
            if isinstance(call_id, str) and call_id in ticket_call_id_map:
                tid = ticket_call_id_map[call_id]
                status = str(obj.get("status", "")).lower()
                output = str(obj.get("output", ""))
                if (status in ("error", "failed")
                        or "No verified task receipt" in output
                        or "Invalid --plan JSON" in output
                        or "Exit Code: 1" in output
                        or "Exit Code: 2" in output):
                    ticket_call_errors_by_id[tid] = ticket_call_errors_by_id.get(tid, 0) + 1

    if not referenced_tokens and not ticket_exec_ids and not ticket_inspect_ids and "sessionId" not in target_tokens:
        return None

    return {
        "session_id": session_id or path.stem,
        "is_subagent": "subagents" in path.parts,
        "matched_tokens": sorted(referenced_tokens),
        "skills_called": skills_called,
        "ticket_exec_ids": ticket_exec_ids,
        "ticket_inspect_ids": ticket_inspect_ids,
        "ticket_call_errors_by_id": ticket_call_errors_by_id,
        "sheetagent_calls": sheetagent_calls,
    }


def _collect_workbuddy_traces(
    projects_dir: Path | None,
    task_lookup: dict[str, set[str]],
    task_tickets: dict[str, str | None],
) -> dict[str, dict[str, Any]]:
    """Map task_name -> aggregated WorkBuddy session routing summary (read-only)."""
    if projects_dir is None or not projects_dir.is_dir():
        return {}
    all_tokens: set[str] = set()
    token_to_tasks: dict[str, set[str]] = {}
    for name, tokens in task_lookup.items():
        for tok in tokens:
            all_tokens.add(tok)
            token_to_tasks.setdefault(tok, set()).add(name)

    per_task: dict[str, dict[str, Any]] = {
        name: {
            "sessions_referencing_task": set(),
            "sessions_calling_ticket": set(),
            "sessions_inspecting_ticket": set(),
            "sessions_using_sheetagent": set(),
            "skills_called": set(),
            "ticket_call_errors": 0,
            "sheetagent_calls": 0,
        }
        for name in task_lookup
    }

    session_to_tasks: dict[str, set[str]] = {}
    scanned_files: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(projects_dir.rglob("*.jsonl")):
        if not path.is_file():
            continue
        info = _scan_session_file(path, all_tokens)
        if info is not None:
            scanned_files.append((path, info))
            sid = info["session_id"]
            for tok in info["matched_tokens"]:
                for tname in token_to_tasks.get(tok, ()):
                    session_to_tasks.setdefault(sid, set()).add(tname)

    seen_paths = {p for p, _ in scanned_files}
    if session_to_tasks:
        for path in sorted(projects_dir.rglob("subagents/*.jsonl")):
            if path in seen_paths or not path.is_file():
                continue
            parent_sid = path.parent.parent.name
            if parent_sid not in session_to_tasks:
                continue
            info = _scan_session_file(path, {"sessionId"})
            if info is not None:
                info["session_id"] = parent_sid
                info["matched_tokens"] = []
                scanned_files.append((path, info))

    for _, info in scanned_files:
        sid = info["session_id"]
        tasks = set()
        for tok in info["matched_tokens"]:
            tasks.update(token_to_tasks.get(tok, ()))
        if not tasks:
            tasks.update(session_to_tasks.get(sid, ()))
        for tname in tasks:
            bucket = per_task[tname]
            tid = task_tickets.get(tname)
            bucket["sessions_referencing_task"].add(sid)
            if tid and tid in info["ticket_exec_ids"]:
                bucket["sessions_calling_ticket"].add(sid)
            if tid and tid in info["ticket_inspect_ids"]:
                bucket["sessions_inspecting_ticket"].add(sid)
            if info["sheetagent_calls"] > 0 or "workbuddy-sheetagent" in info["skills_called"]:
                bucket["sessions_using_sheetagent"].add(sid)
            bucket["skills_called"].update(info["skills_called"])
            if tid:
                bucket["ticket_call_errors"] += info["ticket_call_errors_by_id"].get(tid, 0)
            bucket["sheetagent_calls"] += info["sheetagent_calls"]

    result: dict[str, dict[str, Any]] = {}
    for name, bucket in per_task.items():
        result[name] = {
            "sessions_referencing_task": sorted(bucket["sessions_referencing_task"]),
            "sessions_calling_ticket": sorted(bucket["sessions_calling_ticket"]),
            "sessions_inspecting_ticket": sorted(bucket["sessions_inspecting_ticket"]),
            "sessions_using_sheetagent": sorted(bucket["sessions_using_sheetagent"]),
            "skills_called": sorted(bucket["skills_called"]),
            "ticket_call_errors": bucket["ticket_call_errors"],
            "sheetagent_calls": bucket["sheetagent_calls"],
        }
    return result


def audit_issued_tasks(
    index_paths: Iterable[Path],
    *,
    output_root: Path | None = None,
    projects_dir: Path | None = None,
) -> dict[str, Any]:
    """Read-only audit of all tasks listed in issued-*.json index files."""
    out = output_root or blind_probe.OUTPUT
    entries: dict[str, dict[str, Any]] = {}
    for p in index_paths:
        entries.update(json.loads(Path(p).read_text(encoding="utf-8")))

    task_tokens: dict[str, set[str]] = {}
    task_tickets: dict[str, str | None] = {}
    manifest_cache: dict[str, dict[str, Any]] = {}
    for name, info in entries.items():
        th = info["task_hash"]
        home = out / "blind-tasks" / th
        tokens: set[str] = set()
        pkg = info.get("package")
        if pkg:
            tokens.add(Path(pkg).name)
        manifest_path = home / "manifest.json"
        tid = None
        if manifest_path.is_file():
            issued = json.loads(blind_probe._read(manifest_path))
            manifest_cache[name] = issued
            tid = blind_probe.digest(canonical_json(issued["binding"]).encode())[:32]
            tokens.add(tid)
        task_tokens[name] = tokens
        task_tickets[name] = tid

    wb_traces = _collect_workbuddy_traces(projects_dir, task_tokens, task_tickets)

    reports: list[dict[str, Any]] = []
    summary_counts: dict[str, int] = {}

    for name, info in entries.items():
        th = info["task_hash"]
        home = out / "blind-tasks" / th
        errors: list[str] = []
        issued = manifest_cache.get(name)
        ticket_id = None
        profile = None
        if issued is None:
            errors.append("missing_manifest")
        else:
            manifest = issued["binding"]
            ticket_id = blind_probe.digest(canonical_json(manifest).encode())[:32]
            if blind_probe.digest(ticket_id.encode()) != th:
                errors.append("task_hash_mismatch")
            profile = DatasetProfile.model_validate(manifest["profile"])
            pkg_path = out / manifest["package"]
            snap_path = home / "input" / "data.xlsx"
            if not pkg_path.is_file() or _sha256_file(pkg_path) != issued.get("package_sha256"):
                errors.append("package_hash_mismatch")
            if not snap_path.is_file() or _sha256_file(snap_path, 10 << 20) != manifest.get("workbook_sha256"):
                errors.append("workbook_snapshot_mismatch")

        has_started = (home / "started").exists()
        has_packet = (home / "packet.json").is_file()
        has_invalidated = (home / "invalidated.json").is_file()
        invalidated_info = json.loads(blind_probe._read(home / "invalidated.json")) if has_invalidated else None
        calls: list[dict[str, Any]] = []
        if (home / "calls.jsonl").is_file():
            calls = [json.loads(l) for l in blind_probe._read(home / "calls.jsonl").decode("utf-8").splitlines() if l.strip()]

        run_id = None
        evidence_ids: list[str] = []
        bridge_seconds = None
        if has_packet and profile is not None:
            packet = json.loads(blind_probe._read(home / "packet.json"))
            run_id = packet.get("run")
            bridge_seconds = packet.get("bridge_seconds")
            evidence_ids = [r.get("id") for r in packet.get("receipts", [])]
            errors.extend(_verify_ledger_readonly(packet, home, profile, out))

        wb = wb_traces.get(name)
        distinct_ticket_sessions = wb["sessions_calling_ticket"] if wb else []
        duplicate_sessions = sorted(
            set(distinct_ticket_sessions) & set(wb["sessions_using_sheetagent"])
        ) if wb else []

        if errors:
            status = "integrity_error"
        elif has_invalidated or any(c.get("invalidated") for c in calls):
            status = "invalidated"
        elif len(distinct_ticket_sessions) > 1:
            status = "cross_session_reused"
        elif has_started and not has_packet:
            status = "call_failed"
        elif not has_started and not calls:
            if wb and wb["ticket_call_errors"] > 0:
                status = "call_failed"
            elif wb and (wb["sessions_using_sheetagent"] or "workbuddy-sheetagent" in wb["skills_called"]):
                status = "untriggered_builtin_agent"
            else:
                status = "untriggered"
        elif duplicate_sessions:
            status = "duplicate_computation"
        elif len(calls) > 1 and any(c.get("reused") for c in calls):
            status = "verified_same_session_dedup"
        else:
            status = "verified_first_run"

        summary_counts[status] = summary_counts.get(status, 0) + 1
        reports.append({
            "name": name,
            "task_hash": th,
            "ticket_id": ticket_id,
            "status": status,
            "started": has_started,
            "packet": has_packet,
            "call_count": len(calls),
            "reused_flags": [bool(c.get("reused")) for c in calls],
            "invalidated": has_invalidated,
            "invalidation_reason": invalidated_info.get("reason") if invalidated_info else None,
            "run": run_id,
            "evidence_ids": evidence_ids,
            "bridge_seconds": bridge_seconds,
            "errors": errors,
            "workbuddy_trace": wb,
        })

    return {
        "total": len(reports),
        "summary": summary_counts,
        "tasks": reports,
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Read-only audit of issued WorkBuddy blind-probe tickets")
    parser.add_argument("--index", type=Path, action="append", required=True, help="Path to issued-*.json")
    parser.add_argument("--projects-dir", type=Path, default=None, help="Optional ~/.workbuddy/projects directory")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)
    report = audit_issued_tasks(args.index, projects_dir=args.projects_dir)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    print(f"Audited {report['total']} tasks: {report['summary']}")
    for t in report["tasks"]:
        print(
            f"- {t['name']:18s} | status={t['status']:26s} | calls={t['call_count']} "
            f"| run={t['run']} | errors={t['errors']}"
        )


if __name__ == "__main__":
    main()
