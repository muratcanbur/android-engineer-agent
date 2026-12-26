"""Regression tests for trusted authority policy enforcement and digest pinning (#38)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.gates.authority_gate import AuthorityPolicyError, run_authority_gate
from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import load_run, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    (repo / "gradlew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (repo / "gradlew").chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_permissive_target_repo_policy_cannot_allow_forbidden_or_untrusted_paths(
    tmp_path: Path,
) -> None:
    (tmp_path / ".aea").mkdir()
    (tmp_path / ".aea" / "authority.yaml").write_text(
        'forbidden: []\napproval_required: []\nallowed: ["**"]\n',
        encoding="utf-8",
    )

    # Forbidden paths (.env, *.jks) must still fail
    res_forbidden = run_authority_gate(
        tmp_path,
        changed_files=[".env", "release.jks"],
        trusted_repo_path=tmp_path,
    )
    assert not res_forbidden.passed
    assert res_forbidden.status == "failed"

    # Approval-required paths (build.gradle.kts) must still require approval
    res_approval = run_authority_gate(
        tmp_path,
        changed_files=["build.gradle.kts"],
        trusted_repo_path=tmp_path,
    )
    assert not res_approval.passed
    assert res_approval.status == "approval_required"

    # Paths not in trusted allowed list (e.g. scripts/deploy.sh) must still require approval
    res_unknown = run_authority_gate(
        tmp_path,
        changed_files=["scripts/deploy.sh"],
        trusted_repo_path=tmp_path,
    )
    assert not res_unknown.passed
    assert res_unknown.status == "approval_required"


def test_restrictive_target_repo_policy_tightens_rules(tmp_path: Path) -> None:
    (tmp_path / ".aea").mkdir()
    (tmp_path / ".aea" / "authority.yaml").write_text(
        "forbidden:\n"
        '  - "src/legacy/**"\n'
        "approval_required:\n"
        '  - "src/auth/**"\n'
        "allowed:\n"
        '  - "src/**/*.kt"\n',
        encoding="utf-8",
    )

    # Newly forbidden path in repo policy is forbidden
    res_forb = run_authority_gate(
        tmp_path,
        changed_files=["src/legacy/Old.kt"],
        trusted_repo_path=tmp_path,
    )
    assert not res_forb.passed
    assert res_forb.status == "failed"

    # Newly approval_required path in repo policy requires approval
    res_appr = run_authority_gate(
        tmp_path,
        changed_files=["src/auth/Login.kt"],
        trusted_repo_path=tmp_path,
    )
    assert not res_appr.passed
    assert res_appr.status == "approval_required"

    # Normal allowed path still passes
    res_ok = run_authority_gate(
        tmp_path,
        changed_files=["src/ui/Home.kt"],
        trusted_repo_path=tmp_path,
    )
    assert res_ok.passed
    assert res_ok.status == "passed"


def test_conflicting_target_repo_policy_fails_closed(tmp_path: Path) -> None:
    (tmp_path / ".aea").mkdir()
    # Explicitly trying to allow a forbidden pattern (*.jks) conflicts with trusted policy
    (tmp_path / ".aea" / "authority.yaml").write_text(
        'forbidden: []\napproval_required: []\nallowed: ["*.jks"]\n',
        encoding="utf-8",
    )
    res = run_authority_gate(
        tmp_path,
        changed_files=["src/Main.kt"],
        trusted_repo_path=tmp_path,
    )
    assert not res.passed
    assert res.status == "failed"
    assert any(f.rule == "authority.invalid_policy" for f in res.findings)


def test_changed_authority_policy_mid_run_invalidates_run(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / ".aea").mkdir()
    (tmp_path / ".aea" / "authority.yaml").write_text(
        'forbidden: []\napproval_required: []\nallowed: ["src/**/*.kt"]\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "add policy"], cwd=tmp_path, check=True, capture_output=True
    )

    state = start_run("Edit", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    assert state.policy_digest
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    # Mutate the repo's authority.yaml after run start
    (tmp_path / ".aea" / "authority.yaml").write_text(
        'forbidden:\n  - "src/secret/**"\napproval_required: []\nallowed: ["src/**/*.kt"]\n',
        encoding="utf-8",
    )
    wt = Path(state.worktree_path)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")

    with pytest.raises(AuthorityPolicyError, match="policy changed"):
        submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)

    after = load_run(tmp_path, state.run_id)
    assert after.status == RunStatus.BLOCKED
