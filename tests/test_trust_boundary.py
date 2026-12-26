"""Regression tests for enforced approval, review, and state trust boundaries (#42)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from aea.cli import main as cli_main
from aea.models import RunStatus, Stage, TaskSize
from aea.snapshot import capture_snapshot
from aea.workflow import (
    approve_paths,
    deliver_run,
    load_run,
    run_dir_for,
    sign_approval_attestation,
    sign_review_attestation,
    start_run,
    submit_stage,
)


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


def test_enforced_mode_blocks_when_external_authority_key_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo(tmp_path)
    monkeypatch.setenv("AEA_TRUST_MODE", "enforced")
    monkeypatch.delenv("AEA_AUTHORITY_SECRET", raising=False)
    monkeypatch.delenv("AEA_AUTHORITY_KEY_FILE", raising=False)

    with pytest.raises(PermissionError, match="trust boundary|authority key|secret"):
        start_run("Enforced without key", repo_path=tmp_path, size=TaskSize.TRIVIAL)


def test_enforced_mode_blocks_pty_forged_api_self_review_and_edited_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo(tmp_path)
    secret = "external-operator-secret-key-12345"
    monkeypatch.setenv("AEA_TRUST_MODE", "enforced")
    monkeypatch.setenv("AEA_AUTHORITY_SECRET", secret)

    state = start_run("Protected change", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    assert state.trust_mode == "enforced"
    wt = Path(state.worktree_path)

    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "gradle").mkdir(parents=True, exist_ok=True)
    (wt / "gradle" / "libs.versions.toml").write_text("[versions]\n", encoding="utf-8")
    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT, implementer_id="agent-1")
    assert state.status == RunStatus.AWAITING_APPROVAL

    # 1. Pseudo-terminal (isatty=True) CLI approve without attestation MUST fail
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    rc = cli_main(["--repo", str(tmp_path), "approve", state.run_id, "--operator", "agent"])
    assert rc == 1

    # 2. Direct API approve_paths(..., trusted_operator=True) without attestation MUST fail
    with pytest.raises(PermissionError, match="attestation"):
        approve_paths(tmp_path, state.run_id, operator="agent", trusted_operator=True)

    # 3. Valid external approval attestation succeeds
    snap = capture_snapshot(wt, base_sha=state.base_sha, repo_identity=state.repo_identity)
    app_token = sign_approval_attestation(
        secret=secret,
        run_id=state.run_id,
        candidate_hash=snap.candidate_hash,
        policy_digest=state.policy_digest,
        paths=["gradle/libs.versions.toml"],
        operator="murat",
    )
    state = approve_paths(
        tmp_path,
        state.run_id,
        operator="murat",
        trusted_operator=True,
        attestation=app_token,
    )
    assert state.status == RunStatus.IN_PROGRESS

    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT, implementer_id="agent-1")
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")

    # 4. Unattested review or self-review MUST fail in enforced mode
    with pytest.raises(PermissionError, match="attestation"):
        submit_stage(
            tmp_path,
            state.run_id,
            Stage.REVIEW,
            artifact_path=review_md,
            review_verdict="approve",
            reviewer="other-agent",
        )

    # 5. Valid external review attestation succeeds
    rev_token = sign_review_attestation(
        secret=secret,
        run_id=state.run_id,
        candidate_hash=snap.candidate_hash,
        policy_digest=state.policy_digest,
        verdict="approve",
        reviewer="ext-reviewer",
    )
    state, _ = submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
        reviewer="ext-reviewer",
        review_attestation=rev_token,
    )
    assert state.current_stage == Stage.DELIVER

    # 6. Tampering state.json on disk MUST fail closed on load_run
    sfile = run_dir_for(tmp_path, state.run_id) / "state.json"
    raw = json.loads(sfile.read_text(encoding="utf-8"))
    raw["review_record"]["reviewer"] = "tampered-reviewer"
    sfile.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(PermissionError, match="integrity|forged|tampered"):
        load_run(tmp_path, state.run_id)


def test_advisory_mode_explicitly_identified_and_blocks_skipped_stages(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Advisory run", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    assert state.trust_mode == "advisory"

    # Forging state.json to jump directly to deliver without completing stages/gates must fail
    sfile = run_dir_for(tmp_path, state.run_id) / "state.json"
    raw = json.loads(sfile.read_text(encoding="utf-8"))
    raw["current_stage"] = "deliver"
    raw["review_verdict"] = "approve"
    raw["review_record"] = {"reviewer": "x", "verdict": "approve", "candidate_hash": ""}
    sfile.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(ValueError, match="incomplete|gate|transition|candidate"):
        deliver_run(tmp_path, state.run_id)
