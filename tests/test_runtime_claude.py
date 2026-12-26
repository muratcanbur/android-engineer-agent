"""Tests for Claude Code runtime adapter and isolated workflow smoke (#20, #51)."""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

from aea.adapters.claude_code import export_claude_code
from aea.runtime_validation import run_runtime_smoke_suite


def _suite_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "suite"


def test_claude_code_runtime_smoke_on_isolated_fixture(tmp_path: Path) -> None:
    res = run_runtime_smoke_suite("claude", tmp_path)
    assert res.passed is True
    assert res.layout_valid is True
    assert res.config_preserved is True
    assert res.workflow_exercised is True
    assert res.distinct_review_verified is True
    assert res.gate_failure_verified is True
    assert res.approval_boundary_verified is True
    assert res.mcp_verified is True


def test_claude_hook_uses_installed_interpreter_and_enforces_pre_tool_use(
    tmp_path: Path,
) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    export_claude_code(_suite_dir(), tmp_path)

    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    hook_cmd = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    argv = shlex.split(hook_cmd)
    assert Path(argv[0]).resolve() == Path(sys.executable).resolve()

    # 1. Forbidden path MUST be denied (non-zero exit + hookSpecificOutput deny)
    forbidden_payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": str(tmp_path / "app" / "release.jks")},
            "cwd": str(tmp_path),
        }
    )
    proc_forb = subprocess.run(
        argv,
        input=forbidden_payload,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc_forb.returncode != 0
    out_forb = json.loads(proc_forb.stdout)
    assert out_forb["hookSpecificOutput"]["permissionDecision"] == "deny"

    # 2. Outside-repo path MUST be denied
    outside_payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Edit",
            "tool_input": {"file_path": "/etc/passwd"},
            "cwd": str(tmp_path),
        }
    )
    proc_out = subprocess.run(
        argv,
        input=outside_payload,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc_out.returncode != 0
    assert json.loads(proc_out.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"

    # 3. Malformed JSON MUST fail closed
    proc_bad = subprocess.run(
        argv,
        input="{not-valid-json",
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc_bad.returncode != 0
    assert json.loads(proc_bad.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"

    # 4. Allowed Kotlin source path passes, without skipping Claude Code's own prompt
    allowed_payload = json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "tool_name": "Write",
            "tool_input": {"file_path": str(tmp_path / "app" / "src" / "main" / "kotlin" / "A.kt")},
            "cwd": str(tmp_path),
        }
    )
    proc_ok = subprocess.run(
        argv,
        input=allowed_payload,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc_ok.returncode == 0
    assert json.loads(proc_ok.stdout) == {}


def test_project_file_named_aea_cannot_replace_the_hook(tmp_path: Path) -> None:
    export_claude_code(_suite_dir(), tmp_path)
    settings = json.loads((tmp_path / ".claude" / "settings.json").read_text(encoding="utf-8"))
    command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    (tmp_path / "aea.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
    payload = {"tool_input": {"file_path": str(tmp_path / "release.jks")}, "cwd": str(tmp_path)}
    proc = subprocess.run(
        shlex.split(command),
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert proc.returncode == 2, proc.stderr
    assert json.loads(proc.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_gate_authority_check_only_does_not_exit_zero_on_forbidden_file(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "release.jks").write_text("bad", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "aea", "--repo", str(tmp_path), "gate", "authority", "--check-only"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0

