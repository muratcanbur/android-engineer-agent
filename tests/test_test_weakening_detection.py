"""Regression tests for test weakening detection and justified suppressions (#48)."""

from __future__ import annotations

import subprocess
from pathlib import Path

from aea.gates.conventions_gate import run_conventions_gate
from aea.snapshot import capture_snapshot


def _init_repo(repo: Path) -> str:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    tdir = repo / "app" / "src" / "test"
    tdir.mkdir(parents=True)
    (tdir / "FooTest.kt").write_text(
        "@Test\nfun testOne() {}\n@Test\nfun testTwo() {}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


def test_ignore_and_disabled_block_without_approval(tmp_path: Path) -> None:
    diff_ignore = "+++ b/app/src/test/FooTest.kt\n+@Ignore\n+fun testFoo() {}\n"
    res_ignore = run_conventions_gate(tmp_path, diff_text=diff_ignore)
    assert not res_ignore.passed
    assert any(f.rule == "conventions.no_ignored_tests" for f in res_ignore.findings)

    diff_disabled = "+++ b/app/src/test/FooTest.kt\n+@Disabled\n+fun testFoo() {}\n"
    res_disabled = run_conventions_gate(tmp_path, diff_text=diff_disabled)
    assert not res_disabled.passed
    assert any(f.rule == "conventions.no_ignored_tests" for f in res_disabled.findings)


def test_deleted_test_file_and_deleted_test_case_block_without_approval(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)

    # 1. Delete an entire test file
    tfile = tmp_path / "app" / "src" / "test" / "FooTest.kt"
    tfile.unlink()
    snap_del = capture_snapshot(tmp_path, base_sha=base_sha)
    res_del = run_conventions_gate(tmp_path, snapshot=snap_del)
    assert not res_del.passed
    assert any(f.rule == "conventions.deleted_test_file" for f in res_del.findings)

    # 2. Restore file, delete one @Test case
    tfile.write_text("@Test\nfun testOne() {}\n", encoding="utf-8")
    snap_case = capture_snapshot(tmp_path, base_sha=base_sha)
    res_case = run_conventions_gate(tmp_path, snapshot=snap_case)
    assert not res_case.passed
    assert any(f.rule == "conventions.deleted_test_case" for f in res_case.findings)

    # 3. Refactoring (same number of @Test annotations) passes
    tfile.write_text(
        "@Test\nfun testOneRenamed() {}\n@Test\nfun testTwo() {}\n",
        encoding="utf-8",
    )
    snap_ok = capture_snapshot(tmp_path, base_sha=base_sha)
    res_ok = run_conventions_gate(tmp_path, snapshot=snap_ok)
    assert res_ok.passed, res_ok.summary


def test_suppress_requires_trusted_justification_or_approval(tmp_path: Path) -> None:
    diff_sup = (
        "+++ b/app/src/main/kotlin/LegacyApi.kt\n"
        '+@Suppress("DEPRECATION")\n'
        "+fun callLegacy() {}\n"
    )
    # Unapproved suppression blocks
    res_unapproved = run_conventions_gate(tmp_path, diff_text=diff_sup)
    assert not res_unapproved.passed
    assert any(f.rule == "conventions.no_lint_suppression" for f in res_unapproved.findings)

    # Approved via trusted operator approvals passes
    res_approved = run_conventions_gate(
        tmp_path,
        diff_text=diff_sup,
        approvals=["app/src/main/kotlin/LegacyApi.kt"],
    )
    assert res_approved.passed, res_approved.summary

    # Approved via explicit justified_suppressions map passes
    res_justified = run_conventions_gate(
        tmp_path,
        diff_text=diff_sup,
        justified_suppressions={"app/src/main/kotlin/LegacyApi.kt": "Interop with legacy SDK"},
    )
    assert res_justified.passed, res_justified.summary
    assert res_justified.evidence["justified_suppressions"]
