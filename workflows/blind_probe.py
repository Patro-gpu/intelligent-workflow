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
DEFAULT_REUSE_WINDOW_SECONDS = 15.0
_TRUSTED_SESSION_ENV_VARS = (
    "WORKBUDDY_SESSION_ID",
    "CODEBUDDY_SESSION_ID",
    "CLAUDE_SESSION_ID",
    "ACP_SESSION_ID",
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _resolve_session_context(
    session_id: str | None = None,
    caller_cwd: str | Path | None = None,
) -> dict[str, str | None]:
    """Capture host-side session context without relying on model self-report."""
    raw_sid = session_id
    if raw_sid is None:
        for var in _TRUSTED_SESSION_ENV_VARS:
            val = os.environ.get(var, "").strip()
            if val:
                raw_sid = f"{var}:{val}"
                break
    raw_cwd = str(caller_cwd) if caller_cwd is not None else os.environ.get("SHUZHENG_CALLER_CWD", "").strip()
    if not raw_cwd:
        try:
            raw_cwd = os.getcwd()
        except OSError:
            raw_cwd = ""
    return {
        "session_hash": digest(raw_sid.encode("utf-8")) if raw_sid else None,
        "caller_cwd_hash": digest(raw_cwd.encode("utf-8")) if raw_cwd else None,
    }


def _append_call_log(home: Path, entry: dict) -> None:
    with os.fdopen(os.open(home / "calls.jsonl", os.O_APPEND | os.O_WRONLY | os.O_CREAT |
                           os.O_NOFOLLOW, 0o600), "a") as log:
        log.write(canonical_json(entry) + "\n")


def _invalidate_ticket(home: Path, *, run: str | None, reason: str, ctx: dict[str, str | None],
                       call_started_at: float) -> None:
    marker = home / "invalidated.json"
    record = dict(
        invalidated_at=time.time(),
        reason=reason,
        original_run=run,
        incoming_session_hash=ctx["session_hash"],
        incoming_caller_cwd_hash=ctx["caller_cwd_hash"],
        call_started_at=call_started_at,
    )
    if not marker.exists():
        _write(marker, record)
    _append_call_log(home, dict(
        run=run,
        reused=False,
        invalidated=True,
        reason=reason,
        session_hash=ctx["session_hash"],
        caller_cwd_hash=ctx["caller_cwd_hash"],
        time=time.time(),
    ))


def _check_reuse_policy(
    home: Path,
    *,
    run: str,
    ctx: dict[str, str | None],
    call_started_at: float,
    reuse_window_seconds: float,
) -> str:
    """Allow same-session or in-flight concurrent dedup; invalidate cross-session reuse."""
    if (home / "invalidated.json").exists():
        _invalidate_ticket(home, run=run, reason="already_invalidated", ctx=ctx, call_started_at=call_started_at)
        raise ValueError("Ticket already invalidated; request a fresh package")

    session_file = home / "session.json"
    if not session_file.exists():
        _invalidate_ticket(home, run=run, reason="missing_session_binding", ctx=ctx, call_started_at=call_started_at)
        raise ValueError("Legacy or unbound ticket cannot be reused; request a fresh package")

    recorded = json.loads(_read(session_file))
    rec_sid = recorded.get("session_hash")
    inc_sid = ctx["session_hash"]

    if rec_sid or inc_sid:
        if rec_sid != inc_sid:
            reason = "cross_session_id_mismatch" if (rec_sid and inc_sid) else "session_context_mismatch"
            _invalidate_ticket(home, run=run, reason=reason, ctx=ctx, call_started_at=call_started_at)
            raise ValueError("Cross-session reuse rejected; ticket invalidated")
        return "same_session_id"

    rec_cwd = recorded.get("caller_cwd_hash")
    inc_cwd = ctx["caller_cwd_hash"]
    if rec_cwd and inc_cwd and rec_cwd != inc_cwd:
        _invalidate_ticket(home, run=run, reason="cross_session_cwd_mismatch", ctx=ctx, call_started_at=call_started_at)
        raise ValueError("Cross-session working directory mismatch; ticket invalidated")

    completed_at = float(recorded.get("completed_at", 0.0))
    if call_started_at <= completed_at:
        return "concurrent_inflight"
    if (call_started_at - completed_at) <= max(0.0, float(reuse_window_seconds)):
        return "same_session_window"

    _invalidate_ticket(home, run=run, reason="reuse_window_expired", ctx=ctx, call_started_at=call_started_at)
    raise ValueError("Reuse window expired (possible cross-session reuse); ticket invalidated")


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


_ALLOWED_PROBE_TOOLS = frozenset({"inspect_data", "aggregate", "group_compare", "sensitivity_check"})
_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def _safe_distinct_values(series, max_levels: int = 12) -> list | None:
    """Return bounded, sanitized distinct scalar values for low-cardinality columns only."""
    non_null = series.dropna()
    nunique = int(non_null.nunique())
    if nunique < 1 or nunique > max_levels:
        return None
    raw_vals = non_null.unique().tolist()
    cleaned = []
    for val in raw_vals:
        if hasattr(val, "strftime"):
            item = val.strftime("%Y-%m-%d")
        elif isinstance(val, (bool, int)):
            item = val
        elif isinstance(val, float):
            if not (val == val and abs(val) != float("inf")):
                return None
            item = int(val) if val.is_integer() else round(val, 6)
        else:
            # Handle numpy scalars cleanly
            py_val = val.item() if hasattr(val, "item") else val
            if isinstance(py_val, (bool, int)):
                item = py_val
            elif isinstance(py_val, float):
                if not (py_val == py_val and abs(py_val) != float("inf")):
                    return None
                item = int(py_val) if py_val.is_integer() else round(py_val, 6)
            else:
                text = str(py_val).strip()
                if not text or len(text) > 48 or text.startswith(_FORMULA_STARTS):
                    return None
                item = text
        cleaned.append(item)
    return sorted(cleaned, key=lambda x: str(x))


def build_safe_schema_summary(profile: DatasetProfile, df) -> list[dict]:
    """Build safe schema metadata for restricted planning without leaking raw table rows."""
    items = []
    for col in profile.columns:
        series = df[col.col_id]
        suspicious = any(w.startswith(f"{col.col_id}: suspicious header") for w in profile.quality_warnings)
        distinct = None if suspicious else _safe_distinct_values(series)
        items.append({
            "col_id": col.col_id,
            "name": col.sanitized_name,
            "dtype": col.dtype,
            "role_hint": col.role_hint,
            "nunique": int(series.dropna().nunique()),
            "missing_count": int(series.isna().sum()),
            "distinct_values": distinct,
        })
    return items


def _load_and_verify_workbook(workbook: Path, sheet: str, label: str):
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
    return path, registry, profile, data


def issue(workbook: Path, sheet: str, queries, task: str, label: str, *, metrics=None):
    """Organizer only. Issue a new ZIP and a sealed input snapshot, never an answer."""
    _, _, profile, data = _load_and_verify_workbook(workbook, sheet, label)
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


def issue_open(workbook: Path, sheet: str, task: str, label: str):
    """Organizer only. Issue a plan-free ZIP for open restricted planning on an arbitrary workbook."""
    _, registry, profile, data = _load_and_verify_workbook(workbook, sheet, label)
    df = registry.get_dataframe(profile.dataset_id)
    schema_summary = build_safe_schema_summary(profile, df)
    folder = sandbox_root(OUTPUT / ("delivery-" + secrets.token_hex(12)))
    folder.mkdir(mode=0o700, parents=True)
    package = folder / (label + ".zip")
    binding = dict(
        mode="open",
        sheet=sheet,
        profile=profile.model_dump(mode="json"),
        schema_summary=schema_summary,
        workbook_sha256=digest(data),
        package=package.relative_to(OUTPUT).as_posix(),
        task_sha256=digest(task.encode()),
    )
    ticket = digest(canonical_json(binding).encode())[:32]
    home = _session(ticket)
    home.mkdir(mode=0o700, parents=True)
    inputs = home / "input"
    inputs.mkdir(mode=0o700)
    (inputs / "data.xlsx").write_bytes(data)
    with ZipFile(package, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr("TASK.txt", f"task_id={ticket}\nmode=open\n{task}")
        archive.writestr("data.xlsx", data)
    _write(home / "manifest.json", dict(binding=binding, package_sha256=digest(package.read_bytes())))
    return ticket, package


def _load_verified_ticket(ticket: str):
    home = _session(ticket)
    issued = json.loads(_read(home / "manifest.json"))
    manifest = issued["binding"]
    if digest(canonical_json(manifest).encode())[:32] != ticket:
        raise ValueError("Unexpected task")
    profile = DatasetProfile.model_validate(manifest["profile"])
    if not re.fullmatch(r"delivery-[a-f0-9]{24}/[a-zA-Z0-9_-]{1,40}\.zip", manifest["package"]):
        raise ValueError("Unexpected package")
    package = sandbox_root(OUTPUT / manifest["package"])
    path = sandbox_root(home / "input") / "data.xlsx"
    if (digest(_read(package, 12 << 20)) != issued["package_sha256"]
            or digest(_read(path, 10 << 20)) != manifest["workbook_sha256"]):
        raise ValueError("Snapshot changed")
    return home, issued, manifest, profile, path


class PlanFormatError(ValueError):
    """Submitted --plan JSON did not match the restricted Plan schema."""


def inspect_ticket(ticket: str) -> dict:
    """Strictly read-only schema inspection for restricted planning. Never executes MCP or creates receipts."""
    home, _, manifest, profile, path = _load_verified_ticket(ticket)
    if (home / "invalidated.json").exists():
        raise ValueError("Ticket already invalidated; request a fresh package")
    mode = manifest.get("mode", "registered")
    schema_summary = manifest.get("schema_summary")
    if schema_summary is None:
        registry = build_default_registry(extra_allowed_roots=[path.parent])
        reg_profile = registry.register_table(path, sheet_name=manifest["sheet"])
        schema_summary = build_safe_schema_summary(reg_profile, registry.get_dataframe(reg_profile.dataset_id))
    return {
        "task_hash": home.name,
        "mode": mode,
        "dataset_hash": profile.dataset_hash,
        "sheet": manifest["sheet"],
        "rows": profile.row_count,
        "columns": schema_summary,
        "candidate_group_cols": profile.candidate_group_cols,
        "warnings": profile.quality_warnings,
        "allowed_tools": {
            "inspect_data": ["target_col_id?", "factor_col_id?", "stratify_col_id?"],
            "aggregate": ["target_col_id", "metric(mean|median|sum|count|rate)", "filters?({col_id:scalar},<=3)"],
            "group_compare": ["target_col_id", "group_col_id", "metric(mean|median)", "stratify_col_id?"],
            "sensitivity_check": ["target_col_id", "group_col_id", "method(winsorize_5pct|trim_top_1pct|median_vs_mean|drop_outliers_iqr)"],
        },
        "plan_template": {
            "dataset_hash": profile.dataset_hash,
            "requests": [
                {"tool": "group_compare", "args": {"target_col_id": "col_XX", "group_col_id": "col_YY", "metric": "mean"}},
                {"tool": "aggregate", "args": {"target_col_id": "col_XX", "metric": "sum", "filters": {"col_YY": "val"}}},
                {"tool": "sensitivity_check", "args": {"target_col_id": "col_XX", "group_col_id": "col_YY", "method": "winsorize_5pct"}},
            ],
        },
        "max_requests": 8,
    }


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
                or ev.evidence_id != receipt["id"]
                or ev.tool_id not in _ALLOWED_PROBE_TOOLS
                or ev.tool_id != receipt["tool"]
                or ev.execution_status != "ok"
                or probe.project_receipt_result(ev.result) != receipt["result"]
                or ev.result_hash != digest(canonical_json(ev.result).encode())):
            raise ValueError("Invalid ledger")


def _parse_submitted_plan(raw_plan: probe.Plan | dict | str) -> probe.Plan:
    try:
        if isinstance(raw_plan, probe.Plan):
            return raw_plan
        if isinstance(raw_plan, str):
            if len(raw_plan) > 8192:
                raise PlanFormatError("Plan too large")
            return probe.Plan.model_validate_json(raw_plan)
        if isinstance(raw_plan, dict):
            return probe.Plan.model_validate(raw_plan)
    except PlanFormatError:
        raise
    except Exception as exc:
        raise PlanFormatError("Plan schema mismatch") from exc
    raise PlanFormatError("Invalid plan payload")


def retrieve(
    ticket,
    *,
    plan: probe.Plan | dict | str | None = None,
    session_id: str | None = None,
    caller_cwd: str | Path | None = None,
    reuse_window_seconds: float = DEFAULT_REUSE_WINDOW_SECONDS,
):
    """Serialize concurrent host/agent requests. Never reuse another task's or session's result."""
    import fcntl  # WorkBuddy on macOS
    start = time.monotonic()
    call_started_at = time.time()
    ctx = _resolve_session_context(session_id=session_id, caller_cwd=caller_cwd)
    home, _, manifest, profile, path = _load_verified_ticket(ticket)
    mode = manifest.get("mode", "registered")
    if mode == "open":
        if plan is None:
            raise ValueError("Open ticket requires a validated restricted plan")
        active_plan = _parse_submitted_plan(plan)
    else:
        if plan is not None:
            raise ValueError("Registered ticket does not accept an external plan")
        active_plan = probe.Plan.model_validate(manifest["plan"])
    try:
        normalized_requests = probe.normalize_plan_requests(profile, active_plan)
    except ValueError as exc:
        if mode == "open":
            raise PlanFormatError(str(exc)) from exc
        raise
    plan_hash = digest(canonical_json(normalized_requests).encode())

    with os.fdopen(os.open(home / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache = home / "packet.json"
        reused = cache.exists()
        reuse_kind = None
        if reused:
            packet = json.loads(_read(cache))
            reuse_kind = _check_reuse_policy(
                home,
                run=packet.get("run", ""),
                ctx=ctx,
                call_started_at=call_started_at,
                reuse_window_seconds=reuse_window_seconds,
            )
            session_meta = json.loads(_read(home / "session.json"))
            if mode == "open" and session_meta.get("plan_hash") != plan_hash:
                _append_call_log(home, dict(
                    run=packet.get("run"),
                    reused=False,
                    invalidated=False,
                    reason="plan_mismatch",
                    session_hash=ctx["session_hash"],
                    caller_cwd_hash=ctx["caller_cwd_hash"],
                    time=time.time(),
                ))
                raise ValueError("Plan differs from executed ticket plan; request a fresh package")
        else:
            if (home / "invalidated.json").exists():
                _invalidate_ticket(home, run=None, reason="already_invalidated", ctx=ctx, call_started_at=call_started_at)
                raise ValueError("Ticket already invalidated; request a fresh package")
            # A crashed or partially written run requires a fresh ticket.
            (home / "started").touch(exist_ok=False)
            packet = asyncio.run(probe.execute(profile, path, manifest["sheet"], active_plan, scoped_means=True))
            completed_at = time.time()
            packet.update(task_hash=home.name, rows=profile.row_count, sheet=manifest["sheet"],
                          columns={c.col_id: c.sanitized_name for c in profile.columns},
                          warnings=profile.quality_warnings, bridge_seconds=round(time.monotonic()-start, 3))
            trace = dict(source="shuzheng-excel-audit", timestamp=completed_at,
                         mode=mode, plan_hash=plan_hash,
                         evidence=[r["id"] for r in packet["receipts"]],
                         packet_hash=digest(canonical_json(packet).encode()))
            trace.update({k: packet[k] for k in ("run", "dataset_hash", "task_hash", "rows", "bridge_seconds")})
            session_meta = dict(
                run=packet["run"],
                mode=mode,
                plan_hash=plan_hash,
                session_hash=ctx["session_hash"],
                caller_cwd_hash=ctx["caller_cwd_hash"],
                created_at=call_started_at,
                completed_at=completed_at,
                pid=os.getpid(),
                ppid=os.getppid(),
            )
            _write(sandbox_root(OUTPUT / packet["run"]) / "workbuddy.json", trace)
            _write(home / "session.json", session_meta)
            _write(cache, packet)
        _verify(packet, home, profile)
        _append_call_log(home, dict(
            run=packet["run"],
            reused=reused,
            reuse_kind=reuse_kind,
            invalidated=False,
            session_hash=ctx["session_hash"],
            caller_cwd_hash=ctx["caller_cwd_hash"],
            time=time.time(),
        ))
        return dict(packet, reused=reused)


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--ticket", required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--inspect", action="store_true", help="Read-only schema inspection for open planning")
    group.add_argument("--plan", default=None, help="Inline restricted Plan JSON for open tickets")
    args = parser.parse_args(argv)
    try:
        if args.inspect:
            print(canonical_json(inspect_ticket(args.ticket)))
        else:
            print(canonical_json(retrieve(args.ticket, plan=args.plan)))
    except PlanFormatError:
        parser.exit(
            1,
            'Invalid --plan JSON. Expected {"dataset_hash":"<64-hex>","requests":[{"tool":"...","args":{...}}]} '
            "(1-8 items; run --inspect first to copy dataset_hash and plan_template).\n",
        )
    except Exception:
        parser.exit(1, "No verified task receipt. Check task ID, plan, or request a fresh package.\n")


if __name__ == "__main__":
    main()
