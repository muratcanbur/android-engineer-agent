"""Regression tests for fail-closed worktree isolation and atomic run state (#9)."""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from aea.models import Stage, TaskSize
from aea.workflow import load_run, run_dir_for, save_run, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# App\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_inplace_requires_authorization_and_clean_repo(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    with pytest.raises(ValueError, match="allow_in_place"):
        start_run("Task", repo_path=tmp_path, use_worktree=False)

    (tmp_path / "dirty.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="dirty"):
        start_run("Task", repo_path=tmp_path, use_worktree=False, allow_in_place=True)

    (tmp_path / "dirty.txt").unlink()
    state = start_run("Task", repo_path=tmp_path, use_worktree=False, allow_in_place=True)
    assert state.branch == "main"
    assert Path(state.worktree_path).resolve() == tmp_path.resolve()


def test_invalid_run_id_and_branch_mismatch_rejected(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    with pytest.raises(ValueError, match="Invalid run_id"):
        load_run(tmp_path, "../../etc/passwd")

    state = start_run("Task", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    subprocess.run(
        ["git", "checkout", "-b", "wrong-branch"],
        cwd=wt,
        check=True,
        capture_output=True,
    )
    with pytest.raises(ValueError, match="branch mismatch"):
        load_run(tmp_path, state.run_id)


def test_failed_worktree_creation_fails_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _init_repo(tmp_path)
    import aea.workflow as wf

    orig = wf._run_git

    def fail_worktree(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args and args[0] == "worktree":
            return subprocess.CompletedProcess(args, 128, "", "fatal: worktree failed")
        return orig(args, cwd)

    monkeypatch.setattr(wf, "_run_git", fail_worktree)
    with pytest.raises(RuntimeError, match="Failed to create isolated git worktree"):
        start_run("Task", repo_path=tmp_path)


def test_atomic_save_and_concurrent_submissions(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Concurrent", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    save_run(tmp_path, state)
    assert (run_dir_for(tmp_path, state.run_id) / "state.json.bak").exists()

    def try_submit() -> str:
        try:
            submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
            return "ok"
        except ValueError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: try_submit(), range(2)))

    assert sorted(results) == ["ok", "rejected"]
    persisted = json.loads((run_dir_for(tmp_path, state.run_id) / "state.json").read_text())
    assert persisted["current_stage"] == "implement"
