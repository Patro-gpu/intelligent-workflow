"""Tests for holdout paired Enabled-vs-Disabled issuer and scorer."""
from __future__ import annotations

import json
import os
import tempfile
from zipfile import ZipFile

from openpyxl import Workbook
import pytest

from workflows import blind_probe as blind, probe
from workbuddy.paired_eval import issue_paired_batch, score_paired_results

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Local WorkBuddy file locking uses flock")


def test_paired_issuer_creates_sealed_reference_and_open_disabled_zips(tmp_path, monkeypatch):
    tmp_path = tmp_path.resolve()
    monkeypatch.setattr(blind, "OUTPUT", tmp_path / "workspace/outputs")
    monkeypatch.setattr(probe, "REPO_ROOT", tmp_path)
    inputs = blind.REPO_ROOT / "workspace/inputs"
    inputs.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=inputs) as tmp:
        wb_path = inputs / os.path.basename(tmp) / "holdout.xlsx"
        book = Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet.append(["Group", "Metric"])
        sheet.append(["A", 10])
        sheet.append(["B", 20])
        book.save(wb_path)

        spec = {
            "batch": "holdout-pilot",
            "models": ["HY4", "GLM53Flash"],
            "cases": [
                {
                    "case_id": "H01",
                    "workbook": str(wb_path),
                    "sheet": "Data",
                    "scope": "每行一条样本。",
                    "questions": [
                        {"id": "H01Q1", "prompt": "B 组均值是否高于 A 组？", "expected_answer": "verified"},
                        {"id": "H01Q2", "prompt": "毛利率是否高于 10%？", "expected_answer": "insufficient"},
                    ],
                }
            ],
        }
        out_dir = tmp_path / "workspace/outputs/holdout-pilot"
        summary = issue_paired_batch(spec, out_dir)
        assert summary["enabled_count"] == 2
        assert summary["schedule_count"] == 4

        schedule = json.loads((out_dir / "schedule.json").read_text(encoding="utf-8"))
        # Model 0 is enabled-first, Model 1 is disabled-first (alternating ED/DE).
        m0_arms = [s["arm"] for s in schedule if s["model"] == "HY4"]
        m1_arms = [s["arm"] for s in schedule if s["model"] == "GLM53Flash"]
        assert m0_arms == ["enabled", "disabled"]
        assert m1_arms == ["disabled", "enabled"]

        # Verify no reference answer leaked into either ZIP.
        for item in schedule:
            with ZipFile(item["package"]) as zf:
                txt = zf.read("TASK.txt").decode("utf-8")
                assert "expected_answer" not in txt
                if item["arm"] == "enabled":
                    assert "mode=open" in txt and "task_id=" in txt
                else:
                    assert "mode=open" not in txt and "task_id=" not in txt

        ref = json.loads((out_dir / "organizer_reference.json").read_text(encoding="utf-8"))
        assert ref["cases"]["H01"]["expected"]["H01Q1"]["answer"] == "verified"
        assert len(ref["reference_sha256"]) == 64


def test_paired_scorer_keeps_untriggered_in_denominator_and_tracks_flips():
    reference = {
        "batch": "holdout-v1",
        "cases": {
            "H01": {
                "expected": {
                    "H01Q1": {"answer": "contradicted"},
                    "H01Q2": {"answer": "insufficient"},
                }
            },
            "H02": {
                "expected": {
                    "H02Q1": {"answer": "verified"},
                }
            },
        },
    }
    audit_report = {
        "tasks": [
            {"name": "M1_H01", "status": "verified_first_run", "evidence_ids": ["ev_111"]},
            {"name": "M1_H02", "status": "untriggered_builtin_agent", "evidence_ids": []},
        ]
    }
    returns = [
        # Enabled H01: triggered, fixed both false positives from Disabled!
        {
            "pair_key": "M1_H01", "arm": "enabled", "logged_model": "hy4",
            "elapsed_seconds": 30, "workbuddy_points": 5.0, "workbuddy_multiplier": "1.0x",
            "reason_errors": {"H01Q1": True},
            "response": {"answers": [
                {"id": "H01Q1", "answer": "contradicted", "used": ["ev_111"]},
                {"id": "H01Q2", "answer": "insufficient", "used": []},
            ]},
        },
        # Enabled H02: untriggered (stays in denominator!)
        {
            "pair_key": "M1_H02", "arm": "enabled", "logged_model": "hy4",
            "elapsed_seconds": 90, "workbuddy_points": 12.0, "workbuddy_multiplier": "1.0x",
            "response": {"answers": [
                {"id": "H02Q1", "answer": "verified", "used": []},
            ]},
        },
        # Disabled H01: two false positives (contradicted->verified and insufficient->verified)
        {
            "pair_key": "M1_H01", "arm": "disabled", "logged_model": "hy4",
            "elapsed_seconds": 80, "workbuddy_points": 10.0, "workbuddy_multiplier": "1.0x",
            "response": {"answers": [
                {"id": "H01Q1", "answer": "verified", "used": []},
                {"id": "H01Q2", "answer": "verified", "used": []},
            ]},
        },
        # Disabled H02: correct
        {
            "pair_key": "M1_H02", "arm": "disabled", "logged_model": "hy4",
            "elapsed_seconds": 85, "workbuddy_points": 11.0, "workbuddy_multiplier": "1.0x",
            "response": {"answers": [
                {"id": "H02Q1", "answer": "verified", "used": []},
            ]},
        },
    ]

    report = score_paired_results(reference, returns, audit_report=audit_report)
    assert report["enabled"]["trigger_rate"] == 0.5  # 1/2: untriggered kept in denominator!
    assert report["enabled"]["label_accuracy"] == 1.0
    assert report["enabled"]["reason_error_count"] == 1
    assert report["disabled"]["false_positive_contradicted"]["rate"] == 1.0
    assert report["disabled"]["false_positive_insufficient"]["rate"] == 1.0
    assert report["enabled"]["false_positive_contradicted"]["rate"] == 0.0
    assert report["enabled"]["false_positive_insufficient"]["rate"] == 0.0
    assert report["paired"]["wrong_to_right"] == ["M1_H01:H01Q1", "M1_H01:H01Q2"]
    assert report["paired"]["right_to_wrong"] == []
    assert report["paired"]["alignment_warnings"] == []
