"""Regression tests for validated run state recovery from backup (#53)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from aea.models import Stage
from aea.workflow import load_run, recover_run_state, run_dir_for, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# Test\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)


def test_corrupt_primary_state_blocks_auto_resume_and_recovers_verified_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AEA_AUTHORITY_SECRET", "test-recovery-secret")
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)

    state = start_run(
        "Run recovery test",
        repo,
        use_worktree=False,
        allow_in_place=True,
        trust_mode="enforced",
    )
    wt = Path(state.worktree_path)
    understand_file = wt / ".aea" / "understand.md"
    understand_file.parent.mkdir(parents=True, exist_ok=True)
    understand_file.write_text("# Understand\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=understand_file)

    rdir = run_dir_for(repo, state.run_id)
    state_file = rdir / "state.json"
    bak_file = rdir / "state.json.bak"
    assert bak_file.is_file()

    # Corrupt primary state.json
    state_file.write_text("{corrupt-json", encoding="utf-8")

    # Normal load_run MUST fail closed (never auto-resume corrupt state)
    with pytest.raises((ValueError, json.JSONDecodeError)):
        load_run(repo, state.run_id)

    # Explicit CLI/API recovery restores verified backup without fabricating completed state
    proc = subprocess.run(
        [sys.executable, "-m", "aea", "--repo", str(repo), "recover", state.run_id],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    recovered = load_run(repo, state.run_id)
    assert recovered.run_id == state.run_id
    assert recovered.status.value != "completed"
    assert recovered.completed_stages == []
    assert recovered.current_stage == Stage.UNDERSTAND


def test_tampered_or_fabricated_backup_fails_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AEA_AUTHORITY_SECRET", "test-recovery-secret")
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)

    state = start_run(
        "Tampered backup test",
        repo,
        use_worktree=False,
        allow_in_place=True,
        trust_mode="enforced",
    )
    wt = Path(state.worktree_path)
    understand_file = wt / ".aea" / "understand.md"
    understand_file.parent.mkdir(parents=True, exist_ok=True)
    understand_file.write_text("# Understand\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=understand_file)

    rdir = run_dir_for(repo, state.run_id)
    state_file = rdir / "state.json"
    bak_file = rdir / "state.json.bak"

    # Tamper backup to fabricate completed status without updating MAC / stages
    bak_data = json.loads(bak_file.read_text(encoding="utf-8"))
    bak_data["status"] = "completed"
    bak_file.write_text(json.dumps(bak_data), encoding="utf-8")
    state_file.write_text("{corrupt", encoding="utf-8")

    with pytest.raises(PermissionError, match="integrity|forged|tampered"):
        recover_run_state(repo, state.run_id)

    # Primary state.json must still NOT be replaced with the tampered backup
    assert state_file.read_text(encoding="utf-8") == "{corrupt"


def test_corrupt_backup_json_fails_recovery(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)

    state = start_run("Corrupt bak test", repo, use_worktree=False, allow_in_place=True)
    wt = Path(state.worktree_path)
    understand_file = wt / ".aea" / "understand.md"
    understand_file.parent.mkdir(parents=True, exist_ok=True)
    understand_file.write_text("# Understand\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=understand_file)

    rdir = run_dir_for(repo, state.run_id)
    (rdir / "state.json").write_text("{corrupt", encoding="utf-8")
    (rdir / "state.json.bak").write_text("{also-corrupt", encoding="utf-8")

    with pytest.raises(ValueError, match="backup|corrupt|Corrupt"):
        recover_run_state(repo, state.run_id)
