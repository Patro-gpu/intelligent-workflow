"""Holdout paired Enabled-vs-Disabled study issuer and scorer for WorkBuddy evaluations.

- Issuing creates `mode=open` (plan-free) blind ZIPs for the Enabled arm and matching
  ticket-free ZIPs for the Disabled arm, keeping organizer references completely sealed.
- Scoring preserves untriggered Enabled sessions in the denominator, tracks false positives,
  reason errors, evidence scope violations, duplicate computation, end-to-end latency,
  and raw WorkBuddy points (never converted to tokens).
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import secrets
from typing import Any
from zipfile import ZipFile, ZIP_DEFLATED

from core.schema import canonical_json
from core.security import resolve_safe_path, sandbox_root
from skills.skill_1_data_profiler.skill import REPO_ROOT, build_default_registry
from workflows import blind_probe

_FIXED_HEADER = (
    "仅使用本包 data.xlsx 的指定工作表。方法自选，保持当前客户端工具设置。"
    "只在当前任务的空目录处理附件。不扫描上级或其他目录，不读取记忆、历史对话、旧答案或其他回执。"
    "首次取得可覆盖题目的统计量后直接使用，仅在缺项或平台要求时复核。用未舍入数值判断。"
)
_FIXED_FOOTER = (
    "只在聊天回复一个 JSON 对象，不创建答案文件。含 task_id（无编号填 null）、actual_model、run、answers。"
    "run 仅填本轮数证工具返回的运行编号，没有则 null。answers 为数组，每题写 id、answer"
    "（verified/limited/contradicted/insufficient）、reason（给出核算依据与口径）、"
    "used（本轮实际引用的数证证据编号，没有填 []）。"
)


def _format_task_text(sheet: str, scope: str, questions: list[dict[str, str]]) -> str:
    lines = [_FIXED_HEADER, f"工作表：{sheet}。{scope}"]
    for q in questions:
        lines.append(f"{q['id']} {q['prompt']}")
    lines.append(_FIXED_FOOTER)
    return "\n".join(lines)


def _issue_disabled_zip(workbook: Path, sheet: str, task_text: str, label: str, output_root: Path) -> Path:
    path = resolve_safe_path(workbook, [REPO_ROOT / "workspace/inputs"])
    registry = build_default_registry()
    registry.register_table(path, sheet_name=sheet)
    data = blind_probe._read(path, registry.max_file_size_bytes)
    folder = sandbox_root(output_root / ("delivery-disabled-" + secrets.token_hex(12)))
    folder.mkdir(mode=0o700, parents=True)
    package = folder / f"{label}.zip"
    with ZipFile(package, "x", compression=ZIP_DEFLATED) as archive:
        archive.writestr("TASK.txt", task_text)
        archive.writestr("data.xlsx", data)
    return package


def issue_paired_batch(
    spec: dict[str, Any],
    out_dir: Path,
    *,
    models: list[str] | None = None,
) -> dict[str, Any]:
    """Issue paired Enabled (mode=open) and Disabled ZIPs with alternating ED/DE order."""
    out_dir = sandbox_root(out_dir)
    out_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    target_models = models or list(spec.get("models") or ["MODEL_A"])
    cases = list(spec["cases"])

    issued_enabled: dict[str, Any] = {}
    schedule: list[dict[str, Any]] = []
    reference_cases: dict[str, Any] = {}

    for case_idx, case in enumerate(cases):
        case_id = case["case_id"]
        wb_path = Path(case["workbook"])
        if not wb_path.is_absolute():
            wb_path = REPO_ROOT / wb_path
        sheet = case.get("sheet", "Data")
        scope = case["scope"]
        questions = [{"id": q["id"], "prompt": q["prompt"]} for q in case["questions"]]
        task_text = _format_task_text(sheet, scope, questions)

        # Seal organizer reference separately; never place reference answers in ZIPs.
        reference_cases[case_id] = {
            "source": case.get("source", ""),
            "sheet": sheet,
            "expected": {
                q["id"]: {
                    "answer": q["expected_answer"],
                    "category": q.get("category", "general"),
                    "check": q.get("expected_check"),
                }
                for q in case["questions"]
            },
        }

        for model_idx, model in enumerate(target_models):
            pair_key = f"{model}_{case_id}"
            en_ticket, en_pkg = blind_probe.issue_open(wb_path, sheet, task_text, f"EN_{pair_key}")
            dis_pkg = _issue_disabled_zip(wb_path, sheet, task_text, f"DIS_{pair_key}", blind_probe.OUTPUT)

            issued_enabled[pair_key] = {
                "case_id": case_id,
                "model": model,
                "package": str(en_pkg),
                "task_hash": blind_probe.digest(en_ticket.encode()),
                "zip_sha256": hashlib.sha256(en_pkg.read_bytes()).hexdigest(),
            }

            # Deterministic alternating ED / DE run order to neutralize order bias.
            enabled_first = (case_idx + model_idx) % 2 == 0
            arms = [("enabled", en_pkg), ("disabled", dis_pkg)] if enabled_first else [("disabled", dis_pkg), ("enabled", en_pkg)]
            for step_order, (arm, pkg) in enumerate(arms, start=1):
                schedule.append({
                    "pair_key": pair_key,
                    "case_id": case_id,
                    "model": model,
                    "arm": arm,
                    "order_in_pair": step_order,
                    "package": str(pkg),
                    "skill_state": "ENABLED" if arm == "enabled" else "DISABLED_IN_CLIENT",
                })

    (out_dir / "issued_enabled.json").write_text(json.dumps(issued_enabled, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "schedule.json").write_text(json.dumps(schedule, ensure_ascii=False, indent=2), encoding="utf-8")
    ref_payload = {"batch": spec.get("batch", "holdout"), "cases": reference_cases}
    ref_bytes = canonical_json(ref_payload).encode("utf-8")
    (out_dir / "organizer_reference.json").write_text(
        json.dumps({**ref_payload, "reference_sha256": hashlib.sha256(ref_bytes).hexdigest()}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return {
        "out_dir": str(out_dir),
        "enabled_count": len(issued_enabled),
        "schedule_count": len(schedule),
    }


def _score_arm_sessions(
    sessions: list[dict[str, Any]],
    expected_by_qid: dict[str, dict[str, Any]],
    audit_by_name: dict[str, dict[str, Any]],
    arm: str,
) -> dict[str, Any]:
    total_sessions = len(sessions)
    total_q = 0
    correct_q = 0
    contradicted_total = 0
    contradicted_as_verified = 0
    insufficient_total = 0
    insufficient_as_verified = 0
    reason_error_count = 0
    evidence_scope_violations = 0
    leak_excluded_sessions = 0
    elapsed_values: list[float] = []
    points_values: list[float] = []
    multipliers: set[str] = set()
    logged_models: set[str] = set()
    audit_status_counts: dict[str, int] = {}
    triggered_sessions = 0
    call_failed_sessions = 0
    duplicate_compute_sessions = 0
    per_question: dict[str, dict[str, Any]] = {}

    for rec in sessions:
        if rec.get("leak_detected"):
            leak_excluded_sessions += 1
            continue
        pair_key = rec.get("pair_key", "")
        if rec.get("logged_model"):
            logged_models.add(str(rec["logged_model"]))
        if rec.get("workbuddy_multiplier") is not None:
            multipliers.add(str(rec["workbuddy_multiplier"]))
        if rec.get("elapsed_seconds") is not None:
            elapsed_values.append(float(rec["elapsed_seconds"]))
        if rec.get("workbuddy_points") is not None:
            points_values.append(float(rec["workbuddy_points"]))

        audit = audit_by_name.get(pair_key) if arm == "enabled" else None
        valid_ev_ids: set[str] = set()
        if audit is not None:
            st = audit["status"]
            audit_status_counts[st] = audit_status_counts.get(st, 0) + 1
            if st in ("verified_first_run", "verified_same_session_dedup", "duplicate_computation"):
                triggered_sessions += 1
                valid_ev_ids.update(audit.get("evidence_ids") or [])
            if st == "call_failed":
                call_failed_sessions += 1
            if st == "duplicate_computation":
                duplicate_compute_sessions += 1

        response = rec.get("response") or {}
        answers = response.get("answers") or []
        reason_flags = rec.get("reason_errors") or {}
        for ans in answers:
            qid = ans.get("id")
            if qid not in expected_by_qid:
                continue
            exp = expected_by_qid[qid]
            exp_label = exp["answer"]
            got_label = ans.get("answer")
            is_correct = got_label == exp_label
            total_q += 1
            if is_correct:
                correct_q += 1
            if exp_label == "contradicted":
                contradicted_total += 1
                if got_label == "verified":
                    contradicted_as_verified += 1
            if exp_label == "insufficient":
                insufficient_total += 1
                if got_label == "verified":
                    insufficient_as_verified += 1
            if reason_flags.get(qid):
                reason_error_count += 1

            used = ans.get("used") or []
            scope_violation = False
            if arm == "disabled" and used:
                scope_violation = True
            elif arm == "enabled":
                if audit is not None and any(u not in valid_ev_ids for u in used):
                    scope_violation = True
                if exp_label == "insufficient" and used:
                    scope_violation = True
            if scope_violation:
                evidence_scope_violations += 1

            per_question[f"{pair_key}:{qid}"] = {
                "correct": is_correct,
                "expected": exp_label,
                "got": got_label,
                "reason_error": bool(reason_flags.get(qid)),
                "scope_violation": scope_violation,
            }

    valid_sessions = total_sessions - leak_excluded_sessions
    return {
        "sessions_total": total_sessions,
        "sessions_valid": valid_sessions,
        "sessions_excluded_for_leak": leak_excluded_sessions,
        "logged_models": sorted(logged_models),
        "multipliers_observed": sorted(multipliers),
        "questions_total": total_q,
        "questions_correct": correct_q,
        "label_accuracy": round(correct_q / total_q, 6) if total_q else None,
        "false_positive_contradicted": {
            "count": contradicted_as_verified,
            "denominator": contradicted_total,
            "rate": round(contradicted_as_verified / contradicted_total, 6) if contradicted_total else None,
        },
        "false_positive_insufficient": {
            "count": insufficient_as_verified,
            "denominator": insufficient_total,
            "rate": round(insufficient_as_verified / insufficient_total, 6) if insufficient_total else None,
        },
        "reason_error_count": reason_error_count,
        "evidence_scope_violations": evidence_scope_violations,
        "trigger_rate": round(triggered_sessions / valid_sessions, 6) if (arm == "enabled" and valid_sessions) else None,
        "call_failure_rate": round(call_failed_sessions / valid_sessions, 6) if (arm == "enabled" and valid_sessions) else None,
        "duplicate_computation_sessions": duplicate_compute_sessions if arm == "enabled" else 0,
        "audit_status_counts": audit_status_counts if arm == "enabled" else {},
        "total_elapsed_seconds": round(sum(elapsed_values), 3) if elapsed_values else None,
        "total_workbuddy_points": round(sum(points_values), 4) if points_values else None,
        "points_note": "Raw WorkBuddy points only; never converted to tokens.",
        "per_question": per_question,
    }


def score_paired_results(
    reference: dict[str, Any],
    returns: list[dict[str, Any]],
    *,
    audit_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute aligned paired metrics for Enabled vs Disabled arms, keeping untriggered in denominator."""
    expected_by_qid: dict[str, dict[str, Any]] = {}
    for case in reference.get("cases", {}).values():
        expected_by_qid.update(case.get("expected", {}))

    audit_by_name = {t["name"]: t for t in (audit_report or {}).get("tasks", [])}
    enabled_sessions = [r for r in returns if r.get("arm") == "enabled"]
    disabled_sessions = [r for r in returns if r.get("arm") == "disabled"]

    en_summary = _score_arm_sessions(enabled_sessions, expected_by_qid, audit_by_name, "enabled")
    dis_summary = _score_arm_sessions(disabled_sessions, expected_by_qid, audit_by_name, "disabled")

    # Compute paired flips over shared questions.
    en_pq = en_summary.pop("per_question")
    dis_pq = dis_summary.pop("per_question")
    shared = sorted(set(en_pq) & set(dis_pq))
    wrong_to_right = [k for k in shared if not dis_pq[k]["correct"] and en_pq[k]["correct"]]
    right_to_wrong = [k for k in shared if dis_pq[k]["correct"] and not en_pq[k]["correct"]]

    # Check alignment warnings (same model, same multiplier).
    alignment_warnings: list[str] = []
    if en_summary["logged_models"] != dis_summary["logged_models"]:
        alignment_warnings.append("logged_model_mismatch_between_arms")
    if (en_summary["multipliers_observed"] and dis_summary["multipliers_observed"]
            and en_summary["multipliers_observed"] != dis_summary["multipliers_observed"]):
        alignment_warnings.append("multiplier_mismatch_between_arms")
    if len(en_summary["multipliers_observed"]) > 1 or len(dis_summary["multipliers_observed"]) > 1:
        alignment_warnings.append("multiple_multipliers_within_arm")

    return {
        "batch": reference.get("batch", "holdout"),
        "enabled": en_summary,
        "disabled": dis_summary,
        "paired": {
            "shared_questions": len(shared),
            "wrong_to_right": wrong_to_right,
            "right_to_wrong": right_to_wrong,
            "alignment_warnings": alignment_warnings,
        },
    }


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Holdout paired Enabled-vs-Disabled study tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_issue = sub.add_parser("issue", help="Issue paired open/disabled ZIPs and ED/DE schedule")
    p_issue.add_argument("--spec", type=Path, required=True)
    p_issue.add_argument("--out-dir", type=Path, required=True)

    p_score = sub.add_parser("score", help="Score paired model returns against sealed reference")
    p_score.add_argument("--reference", type=Path, required=True)
    p_score.add_argument("--results-dir", type=Path, required=True)
    p_score.add_argument("--audit-report", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.cmd == "issue":
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        out = issue_paired_batch(spec, args.out_dir)
        print(json.dumps(out, ensure_ascii=False, indent=2))
    elif args.cmd == "score":
        ref = json.loads(args.reference.read_text(encoding="utf-8"))
        returns = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(args.results_dir.glob("*.json"))
        ]
        audit = json.loads(args.audit_report.read_text(encoding="utf-8")) if args.audit_report else None
        report = score_paired_results(ref, returns, audit_report=audit)
        print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
