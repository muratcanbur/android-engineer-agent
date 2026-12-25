"""Regression tests for workflow artifacts, rework transitions, and escalation (#10)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import escalate_run, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# App\n", encoding="utf-8")
    gw = repo / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_standard_run_requires_artifacts_and_blocks_skip_or_deliver_submit(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Feature", repo_path=tmp_path, size=TaskSize.STANDARD)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    # Cannot skip explore
    with pytest.raises(ValueError, match="is at stage 'explore'"):
        submit_stage(tmp_path, state.run_id, Stage.SPEC)

    # Explore requires non-empty artifact
    with pytest.raises(ValueError, match="requires an artifact"):
        submit_stage(tmp_path, state.run_id, Stage.EXPLORE)

    explore_md = tmp_path / "explore.md"
    explore_md.write_text("# Explore\n", encoding="utf-8")
    state, _ = submit_stage(tmp_path, state.run_id, Stage.EXPLORE, artifact_path=explore_md)
    assert state.current_stage == Stage.SPEC

    # Spec requires AC-<n>
    bad_spec = tmp_path / "bad_spec.md"
    bad_spec.write_text("# Spec without criteria\n", encoding="utf-8")
    with pytest.raises(ValueError, match="AC-<n>"):
        submit_stage(tmp_path, state.run_id, Stage.SPEC, artifact_path=bad_spec)

    # Cannot submit deliver via submit_stage
    with pytest.raises(ValueError, match="deliver_run"):
        submit_stage(tmp_path, state.run_id, Stage.DELIVER)


def test_rejected_review_returns_to_implement_and_invalidates_stale(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = tmp_path / "review.md"
    review_md.write_text("Needs tests\n", encoding="utf-8")
    state, _ = submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="request_changes",
    )
    assert state.current_stage == Stage.IMPLEMENT
    assert state.status == RunStatus.IN_PROGRESS
    assert state.review_verdict is None
    assert "verify" not in state.completed_stages


def test_escalation_trivial_to_standard_resets_to_explore(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Small fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    assert state.current_stage == Stage.IMPLEMENT

    escalated = escalate_run(tmp_path, state.run_id, TaskSize.STANDARD, reason="Multi-module")
    assert escalated.size == TaskSize.STANDARD
    assert escalated.current_stage == Stage.EXPLORE

    with pytest.raises(ValueError, match="Cannot escalate"):
        escalate_run(tmp_path, state.run_id, TaskSize.TRIVIAL)
