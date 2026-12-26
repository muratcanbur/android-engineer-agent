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


def test_spec_gate_uses_engine_evidence_and_blocks_fake_refs_and_forged_exceptions(
    tmp_path: Path,
) -> None:
    from aea.gates.spec_gate import run_spec_gate
    from aea.snapshot import ChangeSnapshot

    rdir = tmp_path / ".aea" / "runs" / "r1"
    rdir.mkdir(parents=True)
    spec = rdir / "spec.md"
    spec.write_text("- AC-1: Calc adds\n", encoding="utf-8")
    spec_digest = hashlib.sha256(spec.read_bytes()).hexdigest()

    # Create real JUnit XML report in worktree
    junit_dir = tmp_path / "core" / "data" / "build" / "test-results" / "test"
    junit_dir.mkdir(parents=True)
    junit_xml = junit_dir / "TEST-com.ex.CalcTest.xml"
    junit_bytes = (
        b'<testsuite name="com.ex.CalcTest" tests="1" failures="0" errors="0" skipped="0">'
        b'<testcase classname="com.ex.CalcTest" name="adds"/>'
        b"</testsuite>"
    )
    junit_xml.write_bytes(junit_bytes)
    junit_sha = hashlib.sha256(junit_bytes).hexdigest()

    engine_evs = [
        {
            "task": ":core:data:test",
            "status": "passed",
            "candidate_hash": "cand-real",
            "report_digests": {
                "core/data/build/test-results/test/TEST-com.ex.CalcTest.xml": junit_sha
            },
            "junit": {
                "tests": 1,
                "failures": 0,
                "errors": 0,
                "skipped": 0,
                "status": "executed_passed",
                "report_files": ["core/data/build/test-results/test/TEST-com.ex.CalcTest.xml"],
            },
        }
    ]
    snap = ChangeSnapshot(
        base_sha="base",
        repo_identity="/repo",
        worktree_path=str(tmp_path),
        changed_files=(),
        deleted_files=(),
        renamed_files=(),
        untracked_files=(),
        diff_text="",
        tree_sha="cand-real",
        candidate_hash="cand-real",
    )

    verify = rdir / "verify.json"

    # 1. Nonexistent test ID against engine evidence MUST fail
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "cand-real",
                "spec_digest": spec_digest,
                "criteria_evidence": {
                    "AC-1": {
                        "type": "gradle_test",
                        "ref": "com.fake.NonExistentTest#nope",
                        "passed": True,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    res_fake_ref = run_spec_gate(
        tmp_path,
        run_dir=rdir,
        require_spec=True,
        snapshot=snap,
        engine_task_evidences=engine_evs,
    )
    assert not res_fake_ref.passed

    # 2. Wrong candidate_hash MUST fail
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "cand-wrong",
                "criteria_evidence": {
                    "AC-1": {"type": "gradle_test", "ref": "com.ex.CalcTest#adds", "passed": True}
                },
            }
        ),
        encoding="utf-8",
    )
    res_wrong_hash = run_spec_gate(
        tmp_path,
        run_dir=rdir,
        require_spec=True,
        snapshot=snap,
        engine_task_evidences=engine_evs,
    )
    assert not res_wrong_hash.passed

    # 3. Forged manual_exception without verified authority in enforced mode MUST fail
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "cand-real",
                "criteria_evidence": {
                    "AC-1": {
                        "type": "manual_exception",
                        "passed": True,
                        "provenance": "self",
                        "scope": "all",
                        "approved_by": "aea-implementer",
                        "reason": "skip",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    res_forged_exc = run_spec_gate(
        tmp_path,
        run_dir=rdir,
        require_spec=True,
        snapshot=snap,
        engine_task_evidences=engine_evs,
        trust_mode="enforced",
        authority_secret="secret-key-123",
    )
    assert not res_forged_exc.passed

    # 4. Real executed test ID with matching candidate_hash & spec_digest PASSES
    verify.write_text(
        json.dumps(
            {
                "candidate_hash": "cand-real",
                "spec_digest": spec_digest,
                "criteria_evidence": {
                    "AC-1": {
                        "type": "gradle_test",
                        "ref": "com.ex.CalcTest#adds",
                        "passed": True,
                        "report_path": "core/data/build/test-results/test/TEST-com.ex.CalcTest.xml",
                        "report_sha256": junit_sha,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    res_ok = run_spec_gate(
        tmp_path,
        run_dir=rdir,
        require_spec=True,
        snapshot=snap,
        engine_task_evidences=engine_evs,
    )
    assert res_ok.passed, res_ok.summary
