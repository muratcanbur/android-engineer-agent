"""Tests for the spec-driven workflow state machine and git worktree isolation."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import (
    approve_paths,
    build_review_packet,
    deliver_run,
    run_dir_for,
    start_run,
    submit_stage,
)


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Sample Android App\n", encoding="utf-8")
    gw = repo / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "README.md", "gradlew"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_trivial_workflow_end_to_end(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    state = start_run("Fix greeting typo", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    assert state.current_stage == Stage.UNDERSTAND
    assert Path(state.worktree_path).exists()

    state, _ = submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    assert state.current_stage == Stage.IMPLEMENT

    # Create a clean Kotlin file in worktree
    wt = Path(state.worktree_path)
    kt = wt / "app" / "src" / "main" / "kotlin" / "Greeting.kt"
    kt.parent.mkdir(parents=True, exist_ok=True)
    kt.write_text("fun greet() = \"Hi\"\n", encoding="utf-8")

    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.current_stage == Stage.VERIFY

    state, _ = submit_stage(tmp_path, state.run_id, Stage.VERIFY)
    assert state.current_stage == Stage.REVIEW

    packet = build_review_packet(tmp_path, state.run_id)
    assert packet["run_id"] == state.run_id

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    state, _ = submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    assert state.current_stage == Stage.DELIVER

    delivered = deliver_run(tmp_path, state.run_id)
    assert delivered.status == RunStatus.COMPLETED
    assert Path(delivered.artifacts["report"]).exists()


def test_approval_required_pauses_and_resumes(tmp_path: Path) -> None:
    _init_git_repo(tmp_path)
    state = start_run("Add dependency", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    wt = Path(state.worktree_path)
    (wt / "gradle").mkdir(parents=True, exist_ok=True)
    (wt / "gradle" / "libs.versions.toml").write_text(
        '[versions]\nkotlin = "2.0.0"\n',
        encoding="utf-8",
    )

    state, results = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.status == RunStatus.AWAITING_APPROVAL
    assert "gradle/libs.versions.toml" in state.pending_approvals
    assert any(r.status == "approval_required" for r in results)

    state = approve_paths(tmp_path, state.run_id, operator="murat", trusted_operator=True)
    assert state.status == RunStatus.IN_PROGRESS

    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.current_stage == Stage.VERIFY
    # Verify state.json persisted cleanly
    persisted = json.loads((run_dir_for(tmp_path, state.run_id) / "state.json").read_text())
    assert persisted["current_stage"] == "verify"
