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
