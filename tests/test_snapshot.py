"""Regression tests for canonical run-scoped change snapshots (#6)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.models import Stage, TaskSize
from aea.snapshot import SnapshotError, capture_snapshot
from aea.workflow import build_review_packet, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Keep.kt").write_text("val keep = 1\n", encoding="utf-8")
    (repo / "src" / "ToDelete.kt").write_text("val del = 1\n", encoding="utf-8")
    (repo / "src" / "ToRename.kt").write_text("val ren = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)


def test_start_run_rejects_non_git_and_invalid_base(tmp_path: Path) -> None:
    with pytest.raises(SnapshotError):
        start_run("No git here", repo_path=tmp_path)

    _init_repo(tmp_path)
    with pytest.raises(SnapshotError):
        capture_snapshot(tmp_path, base_sha="0" * 40)


def test_snapshot_covers_all_change_types_and_same_hash(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Complex change", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    assert state.base_sha
    assert state.repo_identity

    wt = Path(state.worktree_path)

    # 1. Committed change on run branch
    (wt / "src" / "Committed.kt").write_text("val c = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/Committed.kt"], cwd=wt, check=True)
    subprocess.run(["git", "commit", "-m", "committed"], cwd=wt, check=True, capture_output=True)

    # 2. Staged change
    (wt / "src" / "Staged.kt").write_text("val s = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/Staged.kt"], cwd=wt, check=True)

    # 3. Unstaged change
    (wt / "src" / "Keep.kt").write_text("val keep = 2\n", encoding="utf-8")

    # 4. Deleted file
    (wt / "src" / "ToDelete.kt").unlink()

    # 5. Renamed file
    subprocess.run(
        ["git", "mv", "src/ToRename.kt", "src/Renamed.kt"],
        cwd=wt,
        check=True,
        capture_output=True,
    )

    # 6. Untracked dotfile + special filename with spaces
    (wt / "src" / ".dotfile.kt").write_text("val dot = 3\n", encoding="utf-8")
    (wt / "src" / "my file (1).kt").write_text("val sp = 4\n", encoding="utf-8")

    snap = capture_snapshot(wt, base_sha=state.base_sha, repo_identity=state.repo_identity)
    assert "src/Committed.kt" in snap.changed_files
    assert "src/Staged.kt" in snap.changed_files
    assert "src/Keep.kt" in snap.changed_files
    assert "src/ToDelete.kt" in snap.deleted_files
    assert ("src/ToRename.kt", "src/Renamed.kt") in snap.renamed_files
    assert "src/.dotfile.kt" in snap.untracked_files
    assert "src/my file (1).kt" in snap.untracked_files

    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    state_after, results = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state_after.current_stage == Stage.VERIFY

    hashes = {r.evidence.get("candidate_hash") for r in results}
    assert hashes == {snap.candidate_hash}

    packet = build_review_packet(tmp_path, state.run_id)
    assert packet["candidate_hash"] == snap.candidate_hash
    assert packet["base_sha"] == state.base_sha
    assert "src/Committed.kt" in packet["changed_files"]
