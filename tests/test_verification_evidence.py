"""Tests for structured build and test evidence collection (#24)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from aea.verification.evidence import (
    execute_planned_task,
    parse_junit_reports,
    parse_lint_reports,
    redact_secrets,
)
from aea.verification.planner import PlannedTask


def test_redact_secrets() -> None:
    raw = "Authorization: Bearer supersecret12345 api_key=AIzaSyDummyKey123456789012345"
    redacted = redact_secrets(raw)
    assert "supersecret12345" not in redacted
    assert "AIzaSyDummyKey" not in redacted
    assert "[REDACTED]" in redacted


def test_junit_classifications(tmp_path: Path) -> None:
    rdir = tmp_path / "build" / "test-results"
    rdir.mkdir(parents=True)
    xml_file = rdir / "TEST-Sample.xml"

    # executed_passed
    xml_file.write_text(
        '<testsuite tests="3" failures="0" errors="0" skipped="0"/>', encoding="utf-8"
    )
    assert parse_junit_reports(tmp_path, ["build/test-results"]).status == "executed_passed"

    # no_tests
    xml_file.write_text(
        '<testsuite tests="0" failures="0" errors="0" skipped="0"/>', encoding="utf-8"
    )
    assert parse_junit_reports(tmp_path, ["build/test-results"]).status == "no_tests"

    # all_skipped
    xml_file.write_text(
        '<testsuite tests="2" failures="0" errors="0" skipped="2"/>', encoding="utf-8"
    )
    assert parse_junit_reports(tmp_path, ["build/test-results"]).status == "all_skipped"

    # executed_failed
    xml_file.write_text(
        '<testsuite tests="2" failures="1" errors="0" skipped="0"/>', encoding="utf-8"
    )
    assert parse_junit_reports(tmp_path, ["build/test-results"]).status == "executed_failed"

    # malformed
    xml_file.write_text("<testsuite broken", encoding="utf-8")
    assert parse_junit_reports(tmp_path, ["build/test-results"]).status == "malformed"

    # stale
    xml_file.write_text(
        '<testsuite tests="1" failures="0" errors="0" skipped="0"/>', encoding="utf-8"
    )
    old_time = time.time() - 3600
    os.utime(xml_file, (old_time, old_time))
    assert (
        parse_junit_reports(tmp_path, ["build/test-results"], min_mtime=time.time() - 10).status
        == "stale"
    )

    # missing
    assert parse_junit_reports(tmp_path, ["nonexistent"]).status == "missing"


def test_lint_parsing(tmp_path: Path) -> None:
    lint_xml = tmp_path / "lint.xml"
    lint_xml.write_text(
        '<issues><issue id="Unused" severity="Warning"/></issues>', encoding="utf-8"
    )
    res = parse_lint_reports(tmp_path, ["lint.xml"])
    assert res.status == "passed"
    assert res.warnings == 1

    lint_xml.write_text(
        '<issues><issue id="Hardcoded" severity="Error"/></issues>', encoding="utf-8"
    )
    res_fail = parse_lint_reports(tmp_path, ["lint.xml"])
    assert res_fail.status == "failed"
    assert res_fail.errors == 1


def test_execute_planned_task_stub_and_timeout(tmp_path: Path) -> None:
    gradlew = tmp_path / "gradlew"
    gradlew.write_text(
        """#!/usr/bin/env bash
mkdir -p app/build/test-results/testDebugUnitTest
cat > app/build/test-results/testDebugUnitTest/TEST-App.xml <<'EOF'
<testsuite tests="2" failures="0" errors="0" skipped="0"/>
EOF
echo "token=mysecrettoken12345"
exit 0
""",
        encoding="utf-8",
    )
    gradlew.chmod(0o755)

    task = PlannedTask(
        task=":app:testDebugUnitTest",
        module=":app",
        category="unit_test",
        required=True,
        rationale="Unit tests",
        command=["./gradlew", ":app:testDebugUnitTest", "--no-daemon"],
        timeout_seconds=30,
        expected_reports=["app/build/test-results/testDebugUnitTest/"],
    )
    ev = execute_planned_task(tmp_path, task, candidate_hash="cand-abc", tool_version="8.10")
    assert ev.status == "passed"
    assert ev.exit_code == 0
    assert ev.candidate_hash == "cand-abc"
    assert "mysecrettoken12345" not in ev.output_tail
    assert ev.junit is not None and ev.junit.status == "executed_passed"
    assert "app/build/test-results/testDebugUnitTest/TEST-App.xml" in ev.report_digests

    # Timeout case
    gradlew.write_text("#!/usr/bin/env bash\nsleep 2\n", encoding="utf-8")
    gradlew.chmod(0o755)
    slow_task = PlannedTask(
        task=":app:slow",
        module=":app",
        category="compile",
        required=True,
        rationale="Slow",
        command=["./gradlew", ":app:slow"],
        timeout_seconds=1,
    )
    ev_to = execute_planned_task(tmp_path, slow_task, candidate_hash="cand-abc")
    assert ev_to.timed_out is True
    assert ev_to.status == "timed_out"


def test_missing_zero_executed_and_stale_reports_fail_closed(
    tmp_path: Path, monkeypatch
) -> None:
    import aea.verification.device as dev_mod
    from aea.verification.device import DeviceTarget, run_instrumented_verification

    gw = tmp_path / "gradlew"
    gw.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)

    unit_task = PlannedTask(
        task=":app:testDebugUnitTest",
        module=":app",
        category="unit_test",
        required=True,
        rationale="Unit tests",
        command=["./gradlew", ":app:testDebugUnitTest"],
        timeout_seconds=30,
        expected_reports=["app/build/test-results/"],
    )
    lint_task = PlannedTask(
        task=":app:lintDebug",
        module=":app",
        category="lint",
        required=True,
        rationale="Lint",
        command=["./gradlew", ":app:lintDebug"],
        timeout_seconds=30,
        expected_reports=["app/build/reports/lint-results-debug.xml"],
    )

    # 1. Missing JUnit & Lint reports -> must fail even though gradlew exited 0
    ev_missing_test = execute_planned_task(tmp_path, unit_task, candidate_hash="c1")
    assert ev_missing_test.status == "failed"
    assert ev_missing_test.junit is not None and ev_missing_test.junit.status == "missing"

    ev_missing_lint = execute_planned_task(tmp_path, lint_task, candidate_hash="c1")
    assert ev_missing_lint.status == "failed"
    assert ev_missing_lint.lint is not None and ev_missing_lint.lint.status == "missing"

    # 2. Zero executed tests (no_tests and all_skipped) -> must fail
    rdir = tmp_path / "app" / "build" / "test-results"
    rdir.mkdir(parents=True)
    xml = rdir / "TEST-Zero.xml"
    xml.write_text('<testsuite tests="0" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
    assert execute_planned_task(tmp_path, unit_task, candidate_hash="c1").status == "failed"

    xml.write_text('<testsuite tests="2" failures="0" errors="0" skipped="2"/>', encoding="utf-8")
    assert execute_planned_task(tmp_path, unit_task, candidate_hash="c1").status == "failed"

    # 3. Stale JUnit report (mtime older than task start) -> must fail
    gw.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    xml.write_text('<testsuite tests="2" failures="0" errors="0" skipped="0"/>', encoding="utf-8")
    old = time.time() - 3600
    os.utime(xml, (old, old))
    ev_stale = execute_planned_task(tmp_path, unit_task, candidate_hash="c1")
    assert ev_stale.status == "failed"
    assert ev_stale.junit is not None and ev_stale.junit.status == "stale"

    # 4. Instrumented verification with missing report -> failed; no device -> not_verified
    dev = DeviceTarget(serial="emulator-5554", state="device", is_emulator=True)
    monkeypatch.setattr(dev_mod, "discover_devices", lambda adb_path=None: [dev])
    inst_res = run_instrumented_verification(tmp_path, candidate_hash="c1")
    assert inst_res.status == "failed"

    monkeypatch.setattr(dev_mod, "discover_devices", lambda adb_path=None: [])
    no_dev_res = run_instrumented_verification(tmp_path, candidate_hash="c1")
    assert no_dev_res.status == "not_verified"

    # 5. Valid fresh lint report -> passed
    lint_xml = tmp_path / "app" / "build" / "reports" / "lint-results-debug.xml"
    lint_xml.parent.mkdir(parents=True, exist_ok=True)
    gw.write_text(
        "#!/usr/bin/env bash\n"
        'echo "<issues><issue id=\\"Unused\\" severity=\\"Warning\\"/></issues>" '
        "> app/build/reports/lint-results-debug.xml\n",
        encoding="utf-8",
    )
    gw.chmod(0o755)
    ev_lint_ok = execute_planned_task(tmp_path, lint_task, candidate_hash="c1")
    assert ev_lint_ok.status == "passed"


def test_failing_task_secret_is_redacted_in_state_backup_artifacts_and_cli_errors(
    tmp_path: Path, capsys
) -> None:
    import subprocess

    from aea.cli import main as cli_main
    from aea.models import Stage, TaskSize
    from aea.workflow import run_dir_for, start_run, submit_stage

    subprocess.run(["git", "init", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=tmp_path, check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    gw = tmp_path / "gradlew"
    gw.write_text(
        "#!/bin/sh\n"
        'echo "Authorization: Bearer supersecret987654"\n'
        'echo "AWS=AKIAIOSFODNN7EXAMPLE"\n'
        'echo "compile error in Main.kt:12" >&2\n'
        "exit 1\n",
        encoding="utf-8",
    )
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    state = start_run("Redaction", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)

    rc = cli_main(["--repo", str(tmp_path), "submit", state.run_id, "--stage", "verify"])
    assert rc == 1
    out = capsys.readouterr().out
    assert "supersecret987654" not in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "compile error in Main.kt:12" in out

    rdir = run_dir_for(tmp_path, state.run_id)
    for fname in ("state.json", "state.json.bak"):
        txt = (rdir / fname).read_text(encoding="utf-8")
        assert "supersecret987654" not in txt
        assert "AKIAIOSFODNN7EXAMPLE" not in txt
