"""Regression tests for immutable candidate binding across verify, review, and deliver (#11)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import deliver_run, load_run, run_dir_for, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    gw = repo / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_post_review_edit_blocks_delivery_and_never_completes(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Edit Main", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)

    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )

    # Post-review modification!
    (wt / "src" / "Main.kt").write_text("fun main() { println(999) }\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Candidate changed"):
        deliver_run(tmp_path, state.run_id)

    after = load_run(tmp_path, state.run_id)
    assert after.status == RunStatus.BLOCKED


def test_implementer_cannot_self_certify_review(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT, implementer_id="agent-1")
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    with pytest.raises(PermissionError, match="cannot self-certify"):
        submit_stage(
            tmp_path,
            state.run_id,
            Stage.REVIEW,
            artifact_path=review_md,
            review_verdict="approve",
            reviewer="agent-1",
        )


def test_commit_failure_blocks_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_repo(tmp_path)
    state = start_run("Fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "src" / "Main.kt").write_text("fun main() { println(2) }\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )

    import aea.workflow as wf

    orig = wf._run_git

    def fail_commit(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "commit":
            return subprocess.CompletedProcess(args, 1, "", "hook rejected commit")
        return orig(args, cwd)

    monkeypatch.setattr(wf, "_run_git", fail_commit)
    with pytest.raises(RuntimeError, match="git commit failed"):
        deliver_run(tmp_path, state.run_id)
    assert load_run(tmp_path, state.run_id).status == RunStatus.BLOCKED
