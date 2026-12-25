"""Negative and positive regression tests for Issue #8 (trusted approval binding)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.cli import main as cli_main
from aea.mcp_server import handle_request
from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import approve_paths, load_run, save_run, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# App\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_agent_cannot_self_approve_via_mcp_or_non_tty_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _init_repo(tmp_path)
    state = start_run("Need dep", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    wt = Path(state.worktree_path)
    (wt / "gradle").mkdir(parents=True, exist_ok=True)
    (wt / "gradle" / "libs.versions.toml").write_text("[versions]\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)

    # 1. MCP aea_approve must fail closed
    resp = handle_request(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "aea_approve", "arguments": {"run_id": state.run_id}},
        },
        tmp_path,
    )
    assert resp is not None
    assert resp["result"]["isError"] is True

    # 2. Non-TTY CLI aea approve must fail closed
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    rc = cli_main(["--repo", str(tmp_path), "approve", state.run_id])
    assert rc == 1

    # 3. Direct untrusted API call must fail closed
    with pytest.raises(PermissionError):
        approve_paths(tmp_path, state.run_id, trusted_operator=False)


def test_stale_arbitrary_and_tampered_approvals_rejected(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Need dep", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    # No pending approvals yet -> reject arbitrary approval
    with pytest.raises(ValueError, match="no pending approvals"):
        approve_paths(
            tmp_path,
            state.run_id,
            paths=["gradle/libs.versions.toml"],
            trusted_operator=True,
        )

    wt = Path(state.worktree_path)
    (wt / "gradle").mkdir(parents=True, exist_ok=True)
    (wt / "gradle" / "libs.versions.toml").write_text("[versions]\n", encoding="utf-8")
    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.status == RunStatus.AWAITING_APPROVAL

    # Approve as trusted operator
    state = approve_paths(tmp_path, state.run_id, operator="murat", trusted_operator=True)
    assert len(state.approval_records) == 1

    # Modify the candidate AFTER approval -> old approval becomes stale!
    (wt / "gradle" / "libs.versions.toml").write_text(
        "[versions]\nkotlin = '2.1'\n",
        encoding="utf-8",
    )
    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.status == RunStatus.AWAITING_APPROVAL

    # Tampered approval record (wrong run_id) does not bypass gate
    loaded = load_run(tmp_path, state.run_id)
    loaded.approval_records.append(
        {
            "run_id": "other-run",
            "candidate_hash": "bad",
            "paths": ["gradle/libs.versions.toml"],
            "operator": "x",
        }
    )
    save_run(tmp_path, loaded)
    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.status == RunStatus.AWAITING_APPROVAL
