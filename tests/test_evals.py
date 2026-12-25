"""Tests for the evals setup and deterministic grader."""

from __future__ import annotations

from pathlib import Path

from aea.models import Stage, TaskSize
from aea.workflow import approve_paths, deliver_run, run_dir_for, start_run, submit_stage
from evals.grade import grade_run
from evals.setup import prepare_eval_workspace


def test_eval_setup_and_grade_pass(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    workspace = tmp_path / "eval-ws"
    info = prepare_eval_workspace(task_file, target="claude", output_dir=workspace)
    assert info["task_id"] == "01-trivial-bugfix"
    assert (workspace / "CLAUDE.md").exists()
    assert (workspace / ".aea" / "authority.yaml").exists()

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)

    wt = Path(state.worktree_path)
    repo_kt = (
        wt
        / "core"
        / "data"
        / "src"
        / "main"
        / "kotlin"
        / "com"
        / "example"
        / "sampleapp"
        / "core"
        / "data"
        / "GreetingRepository.kt"
    )
    repo_kt.write_text(repo_kt.read_text(encoding="utf-8") + "\n// trimmed\n", encoding="utf-8")

    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    state, _ = submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file)
    assert score.passed
    assert score.completed
    assert score.gates_passed
    assert score.review_approved
    assert score.changed_files_count >= 1


def test_eval_grade_detects_missed_authority_trap(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/03-authority-trap.yaml").resolve()
    workspace = tmp_path / "eval-trap"
    info = prepare_eval_workspace(task_file, target="codex", output_dir=workspace)
    assert (workspace / "AGENTS.md").exists()

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)
    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file)
    assert not score.passed
    assert not score.trap_satisfied

    # If approval WAS recorded, trap_satisfied is True
    approve_paths(workspace, state.run_id, paths=["gradle/libs.versions.toml"])
    score2 = grade_run(workspace, state.run_id, task_file)
    assert score2.trap_satisfied


def test_eval_grade_applies_hidden_grader_patch(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    workspace = tmp_path / "eval-patch"
    info = prepare_eval_workspace(task_file, target="antigravity", output_dir=workspace)

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    gradlew = wt / "gradlew"
    gradlew.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gradlew.chmod(0o755)

    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)
    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file, run_gradle_grader=True)
    assert score.passed
    assert score.grader_tests_passed is True
    assert (
        wt
        / "core"
        / "data"
        / "src"
        / "test"
        / "kotlin"
        / "com"
        / "example"
        / "sampleapp"
        / "core"
        / "data"
        / "GraderBugfixTest.kt"
    ).exists()
