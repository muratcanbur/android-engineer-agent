"""Regression tests for git-diff-independent security scanning (#39)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from aea.gates.security_gate import run_security_gate
from aea.snapshot import capture_snapshot


def _init_repo(repo: Path) -> str:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.parametrize("config_key", ["diff.noprefix", "diff.mnemonicPrefix"])
def test_secret_detected_despite_git_diff_prefix_config(tmp_path: Path, config_key: str) -> None:
    base_sha = _init_repo(tmp_path)
    subprocess.run(["git", "config", config_key, "true"], cwd=tmp_path, check=True)
    (tmp_path / "src" / "Main.kt").write_text(
        'val api_key = "sk_live_1234567890abcdef"\n', encoding="utf-8"
    )

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res_snap = run_security_gate(tmp_path, snapshot=snap)
    assert not res_snap.passed
    assert res_snap.status == "failed"

    res_standalone = run_security_gate(tmp_path)
    assert not res_standalone.passed
    assert res_standalone.status == "failed"


def test_secret_detected_despite_gitattributes_minus_diff(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)
    (tmp_path / ".gitattributes").write_text("*.kt -diff\n", encoding="utf-8")
    (tmp_path / "src" / "Main.kt").write_text(
        'val api_key = "sk_live_1234567890abcdef"\n', encoding="utf-8"
    )

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res_snap = run_security_gate(tmp_path, snapshot=snap)
    assert not res_snap.passed
    assert res_snap.status == "failed"

    res_standalone = run_security_gate(tmp_path)
    assert not res_standalone.passed
    assert res_standalone.status == "failed"


def test_secret_on_leading_plus_plus_line_detected(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)
    (tmp_path / "src" / "Main.kt").write_text(
        '++val api_key = "sk_live_1234567890abcdef"\n', encoding="utf-8"
    )

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res_snap = run_security_gate(tmp_path, snapshot=snap)
    assert not res_snap.passed
    assert res_snap.status == "failed"

    res_standalone = run_security_gate(tmp_path)
    assert not res_standalone.passed
    assert res_standalone.status == "failed"


def test_untracked_file_secret_detected_in_standalone_and_snapshot(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)
    (tmp_path / "src" / "UntrackedSecret.kt").write_text(
        'val token = "ghp_1234567890abcdef1234"\n', encoding="utf-8"
    )

    res_standalone = run_security_gate(tmp_path)
    assert not res_standalone.passed
    assert res_standalone.status == "failed"

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res_snap = run_security_gate(tmp_path, snapshot=snap)
    assert not res_snap.passed
    assert res_snap.status == "failed"


def test_unscannable_file_fails_closed(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)
    bad = tmp_path / "src" / "BinarySecret.kt"
    bad.write_bytes(b"\xff\xfe\x00\x00api_key=sk_live_1234567890abcdef")

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res_snap = run_security_gate(tmp_path, snapshot=snap)
    assert not res_snap.passed
    assert res_snap.status == "failed"
    assert any(f.rule == "security.unscannable_file" for f in res_snap.findings)

    if os.geteuid() != 0:
        unreadable = tmp_path / "src" / "Unreadable.kt"
        unreadable.write_text("val x = 1\n", encoding="utf-8")
        unreadable.chmod(0o000)
        try:
            res_perm = run_security_gate(tmp_path)
            assert not res_perm.passed
            assert res_perm.status == "unavailable"
            assert "src/Unreadable.kt" in res_perm.summary
        finally:
            unreadable.chmod(0o644)
