"""Regression tests for unified secret detection coverage (#41)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.gates.security_gate import run_security_gate
from aea.snapshot import capture_snapshot
from aea.verification.scanners import run_project_scanners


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


@pytest.mark.parametrize(
    ("rel_path", "line"),
    [
        ("src/Auth.kt", 'val password: String = "MyS3cr3tP@ssword!"'),
        ("src/Auth.kt", 'var apiKey: String? = "sk_live_1234567890abcdef1234"'),
        (
            "app/build.gradle.kts",
            'buildConfigField("String", "API_KEY", "\\"AIzaSyDaGmWKa4JsXZ-HjGw7ISLn_3namBGew\\"")',
        ),
        ("src/Key.kt", 'val key = "-----BEGIN RSA PRIVATE KEY-----"'),
        ("src/Aws.kt", 'val aws = "AKIAIOSFODNN7EXAMPLE"'),
        ("src/Gh.kt", 'val gh = "ghp_1234567890abcdef1234567890"'),
    ],
)
def test_unified_scanners_detect_common_secrets_without_logging_values(
    tmp_path: Path, rel_path: str, line: str
) -> None:
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(line + "\n", encoding="utf-8")

    # 1. security_gate
    res_gate = run_security_gate(tmp_path, added_lines={rel_path: [(1, line)]})
    assert not res_gate.passed
    assert res_gate.status == "failed"
    for f in res_gate.findings:
        assert "MyS3cr3tP@ssword!" not in f.message
        assert "sk_live_" not in f.message
        assert "AIzaSyDa" not in f.message
        assert "AKIAIOSFODNN7EXAMPLE" not in f.message
        assert "ghp_123456" not in f.message

    # 2. project scanners (must agree with security_gate)
    report = run_project_scanners(tmp_path)
    assert not report.passed
    assert len(report.blocking_findings) >= 1


def test_benign_placeholders_do_not_trigger_false_positives(tmp_path: Path) -> None:
    lines = {
        "src/Config.kt": [
            (1, 'val password: String = "changeme"'),
            (2, 'val apiKey: String = "${API_KEY_ENV}"'),
            (3, 'val token: String = "placeholder"'),
            (4, 'val secret: String = "<YOUR_SECRET>"'),
        ],
        "app/build.gradle.kts": [
            (5, 'buildConfigField("String", "API_KEY", "\\"${localProps.getProperty("key")}\\"")'),
        ],
    }
    res = run_security_gate(tmp_path, added_lines=lines)
    assert res.passed, res.findings


def test_removed_secret_in_newly_delivered_branch_history_is_detected(tmp_path: Path) -> None:
    base_sha = _init_repo(tmp_path)

    # Commit 1 on branch adds a secret
    (tmp_path / "src" / "Leaky.kt").write_text(
        'val password: String = "TopSecretPass1234!"\n', encoding="utf-8"
    )
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "add secret"], cwd=tmp_path, check=True, capture_output=True
    )

    # Commit 2 removes the secret from HEAD/working tree
    (tmp_path / "src" / "Leaky.kt").write_text("val safe = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "remove secret"], cwd=tmp_path, check=True, capture_output=True
    )

    snap = capture_snapshot(tmp_path, base_sha=base_sha)
    res = run_security_gate(tmp_path, snapshot=snap)
    assert not res.passed
    assert res.status == "failed"
    assert any("history" in f.message.lower() or "secret" in f.rule for f in res.findings)
