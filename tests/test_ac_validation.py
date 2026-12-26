"""Tests for AC-to-evidence validation and Android fixture positive/negative checks (#33)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from aea.intelligence.profile import discover_project_profile
from aea.verification.ac_validator import validate_acceptance_evidence
from aea.verification.planner import build_verification_plan

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_ac_validation_positive_and_manual_exception(tmp_path: Path) -> None:
    report = tmp_path / "TEST-App.xml"
    report_bytes = b'<testsuite tests="1" failures="0" errors="0" skipped="0"/>'
    report.write_bytes(report_bytes)
    digest = hashlib.sha256(report_bytes).hexdigest()

    spec = tmp_path / "spec.md"
    spec.write_text(
        "- AC-1: Unit tests pass.\n"
        "- AC-2 [device]: Rotation preserves state.\n",
        encoding="utf-8",
    )
    verify = tmp_path / "verify.json"
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "cand-123",
                "criteria_evidence": {
                    "AC-1": {
                        "type": "gradle_test",
                        "ref": ":app:testDebugUnitTest",
                        "passed": True,
                        "report_path": "TEST-App.xml",
                        "report_sha256": digest,
                    },
                    "AC-2": {
                        "type": "manual_exception",
                        "passed": True,
                        "provenance": "operator@local 2026-12-26",
                        "scope": "No physical device attached; verified in emulator smoke",
                        "approved_by": "operator",
                        "reason": "CI headless runner without emulator",
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    res = validate_acceptance_evidence(
        spec,
        verify,
        expected_candidate_hash="cand-123",
        worktree_path=tmp_path,
        strict_candidate=True,
    )
    assert res.passed is True
    assert res.evidence["manual_exceptions"] == ["AC-2"]


def test_ac_validation_rejects_hash_mismatch_missing_device_and_bad_digest(tmp_path: Path) -> None:
    report = tmp_path / "TEST-App.xml"
    report.write_text("<testsuite tests='1'/>", encoding="utf-8")

    spec = tmp_path / "spec.md"
    spec.write_text("- AC-1 [device]: Instrumented UI check.\n", encoding="utf-8")
    verify = tmp_path / "verify.json"

    # 1. Candidate hash mismatch
    verify.write_text(
        json.dumps({"candidate_hash": "old-hash", "criteria_evidence": {}}),
        encoding="utf-8",
    )
    r1 = validate_acceptance_evidence(spec, verify, expected_candidate_hash="new-hash")
    assert r1.passed is False

    # 2. Unit test supplied where [device] is required
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "new-hash",
                "criteria_evidence": {
                    "AC-1": {"type": "gradle_test", "ref": ":app:testDebugUnitTest", "passed": True}
                },
            }
        ),
        encoding="utf-8",
    )
    r2 = validate_acceptance_evidence(spec, verify, expected_candidate_hash="new-hash")
    assert r2.passed is False
    assert "requires device" in r2.findings[0].message

    # 3. Report SHA mismatch
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "new-hash",
                "criteria_evidence": {
                    "AC-1": {
                        "type": "device",
                        "ref": ":app:connectedDebugAndroidTest",
                        "passed": True,
                        "report_path": "TEST-App.xml",
                        "report_sha256": "0" * 64,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    r3 = validate_acceptance_evidence(
        spec, verify, expected_candidate_hash="new-hash", worktree_path=tmp_path
    )
    assert r3.passed is False
    assert "report_sha256 mismatch" in r3.findings[0].message


def test_real_android_fixture_positive_and_deliberately_failing(tmp_path: Path) -> None:
    profile = discover_project_profile(SAMPLE_APP)
    assert profile.is_android_project is True
    plan = build_verification_plan(SAMPLE_APP)
    assert not plan.blocked

    spec = tmp_path / "spec.md"
    spec.write_text(
        "- AC-1: Sample app builds.\n- AC-2: Deliberately unverified.\n", encoding="utf-8"
    )
    verify = tmp_path / "verify.json"
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "sample-cand",
                "criteria_evidence": {
                    "AC-1": {"type": "gradle_test", "ref": ":app:testDebugUnitTest", "passed": True}
                },
            }
        ),
        encoding="utf-8",
    )
    res = validate_acceptance_evidence(spec, verify, expected_candidate_hash="sample-cand")
    assert res.passed is False
    assert any(f.rule == "spec.uncovered_criterion" for f in res.findings)
