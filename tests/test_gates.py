"""Tests for automated verification gates."""

from __future__ import annotations

import json
from pathlib import Path

from aea.gates.authority_gate import run_authority_gate
from aea.gates.conventions_gate import run_conventions_gate
from aea.gates.gradle_gate import run_gradle_gate
from aea.gates.security_gate import run_security_gate
from aea.gates.spec_gate import run_spec_gate


def test_authority_gate_allows_kotlin_sources(tmp_path: Path) -> None:
    res = run_authority_gate(tmp_path, changed_files=["app/src/main/kotlin/Main.kt"])
    assert res.passed
    assert res.status == "passed"


def test_authority_gate_requires_approval_for_gradle_and_manifest(tmp_path: Path) -> None:
    res = run_authority_gate(
        tmp_path,
        changed_files=["gradle/libs.versions.toml", "app/src/main/AndroidManifest.xml"],
    )
    assert not res.passed
    assert res.status == "approval_required"
    assert set(res.evidence["approval_required_files"]) == {
        "gradle/libs.versions.toml",
        "app/src/main/AndroidManifest.xml",
    }

    approved = run_authority_gate(
        tmp_path,
        approvals=["gradle/libs.versions.toml", "app/src/main/AndroidManifest.xml"],
        changed_files=["gradle/libs.versions.toml", "app/src/main/AndroidManifest.xml"],
    )
    assert approved.passed


def test_authority_gate_blocks_forbidden_keystore(tmp_path: Path) -> None:
    res = run_authority_gate(tmp_path, changed_files=["app/release.jks"])
    assert not res.passed
    assert res.status == "failed"


def test_security_gate_catches_secret_and_logging(tmp_path: Path) -> None:
    added = {
        "app/src/main/kotlin/Auth.kt": [
            (10, 'val apiKey = "super_secret_key_123456"'),
            (11, 'Log.d("Auth", "token=$token")'),
        ]
    }
    res = run_security_gate(tmp_path, added_lines=added)
    assert not res.passed
    assert res.status == "failed"
    assert len(res.findings) == 2


def test_security_gate_passes_clean_kotlin(tmp_path: Path) -> None:
    added = {
        "app/src/main/kotlin/Greeting.kt": [
            (5, "fun greet(name: String): String = \"Hello, $name\""),
        ]
    }
    res = run_security_gate(tmp_path, added_lines=added)
    assert res.passed


def test_conventions_gate_blocks_ignored_tests(tmp_path: Path) -> None:
    (tmp_path / "AGENTS.md").write_text("# Rules\n", encoding="utf-8")
    diff = "+++ b/app/src/test/kotlin/FooTest.kt\n+@Ignore\n+fun testFoo() {}\n"
    res = run_conventions_gate(tmp_path, diff_text=diff)
    assert not res.passed
    assert res.status == "failed"
    assert "AGENTS.md" in res.evidence["convention_files"]


def test_spec_gate_verifies_acceptance_criteria(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "spec.md").write_text(
        "- AC-1: Login succeeds\n- AC-2: Error shown\n",
        encoding="utf-8",
    )

    missing = run_spec_gate(tmp_path, run_dir=run_dir)
    assert not missing.passed

    evidence = {"AC-1": "LoginTest#succeeds", "AC-2": "LoginTest#error"}
    (run_dir / "verify.json").write_text(
        json.dumps({"criteria_evidence": evidence}),
        encoding="utf-8",
    )
    ok = run_spec_gate(tmp_path, run_dir=run_dir)
    assert ok.passed


def test_gradle_gate_skips_when_no_gradlew(tmp_path: Path) -> None:
    res = run_gradle_gate(tmp_path)
    assert res.passed
    assert res.status == "skipped"
