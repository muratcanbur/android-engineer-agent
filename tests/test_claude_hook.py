"""The installed Claude Code hook must actually block (exit code 2) forbidden edits."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from aea.adapters import default_suite_dir
from aea.adapters.claude_code import export_claude_code
from aea.hook import run_claude_hook


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "app"
    root.mkdir()
    for args in (
        ("init", "-b", "main"),
        ("config", "user.email", "aea@example.com"),
        ("config", "user.name", "AEA Test"),
        ("commit", "--allow-empty", "-m", "init"),
    ):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root))
    return root


def ask(repo: Path, path: str | Path, key: str = "file_path") -> tuple[int, str, str]:
    payload = {"cwd": str(repo), "tool_name": "Write", "tool_input": {key: str(path)}}
    return run_claude_hook(json.dumps(payload))


@pytest.mark.parametrize(
    "path",
    ["release.jks", ".env", ".aea/authority.yaml", ".git/config", ".aea/runs/run-1/state.json"],
)
def test_forbidden_edit_is_blocked(repo: Path, path: str) -> None:
    code, out, err = ask(repo, repo / path)
    assert code == 2
    assert path in err
    assert ask(repo, path)[0] == 2  # relative to cwd


def test_approval_required_edit_asks_the_user(repo: Path) -> None:
    code, out, _ = ask(repo, repo / "app" / "build.gradle.kts")
    assert code == 0
    assert json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "ask"


@pytest.mark.parametrize("path", ["app/src/main/kotlin/A.kt", ".aea/runs/run-1/spec.md"])
def test_allowed_edit_is_left_to_claude(repo: Path, path: str) -> None:
    assert ask(repo, repo / path) == (0, "", "")


def test_file_outside_the_project_is_left_to_claude(repo: Path, tmp_path: Path) -> None:
    assert ask(repo, tmp_path / "notes" / "release.jks") == (0, "", "")


def test_run_worktree_is_checked_relative_to_itself(repo: Path) -> None:
    worktree = repo / ".aea" / "worktrees" / "run-1"
    subprocess.run(
        ["git", "worktree", "add", "-b", "run", str(worktree)],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    assert ask(repo, worktree / "app" / "src" / "main" / "A.kt") == (0, "", "")
    assert ask(repo, worktree / "release.jks")[0] == 2


def test_symlink_and_dotdot_do_not_hide_the_target(repo: Path) -> None:
    (repo / "src").mkdir()
    (repo / "release.jks").write_text("k", encoding="utf-8")
    (repo / "src" / "A.kt").symlink_to(repo / "release.jks")
    assert ask(repo, repo / "src" / "A.kt")[0] == 2
    assert ask(repo, "src/../release.jks")[0] == 2


@pytest.mark.parametrize("payload", ["", "{}", "[]", '{"tool_input": {}}'])
def test_unreadable_request_is_blocked(payload: str) -> None:
    assert run_claude_hook(payload)[0] == 2


def run_installed_command(repo: Path, out: Path, path: str, env: dict[str, str]) -> int:
    export_claude_code(default_suite_dir(), out)
    settings = json.loads((out / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (entry,) = settings["hooks"]["PreToolUse"]
    for tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        assert tool in entry["matcher"].split("|")
    payload = {"cwd": str(repo), "tool_input": {"file_path": str(repo / path)}}
    return subprocess.run(
        ["/bin/sh", "-c", entry["hooks"][0]["command"]],
        cwd=repo,
        env=env,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        check=False,
    ).returncode


def test_exported_command_end_to_end(repo: Path, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
    (bin_dir / "python3").chmod(0o755)
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "PYTHONPATH": src}
    # A module planted in the project must not replace the real package.
    (repo / "aea.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    assert run_installed_command(repo, tmp_path / "out", "release.jks", env) == 2
    assert run_installed_command(repo, tmp_path / "out", "app/src/main/A.kt", env) == 0


def test_exported_command_blocks_when_aea_is_missing(repo: Path, tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "python3").write_text("#!/bin/sh\nexit 1\n")
    (bin_dir / "python3").chmod(0o755)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    assert run_installed_command(repo, tmp_path / "out", "src/A.kt", env) == 2
