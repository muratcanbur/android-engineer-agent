"""Pre-edit policy hook for Claude Code (`aea hook claude`).

This is an early warning for the agent's file-editing tools. It does not see files written by
shell commands; the authority gate and delivery check are what bind a run.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from aea.gates.authority_gate import classify_path, load_authority_policy
from aea.models import AuthorityDecision
from aea.snapshot import SnapshotError, resolve_git_identity

# Claude Code blocks a tool call only on exit code 2; any other failure lets it through.
BLOCK = 2

# Marks the settings entry as AEA's, so that install/uninstall can find it.
HOOK_MARKER = "aea hook claude"
_LEGACY_MARKER = "aea gate authority --check-only"

# -P keeps a file named aea.py in the project from replacing the real package.
CLAUDE_HOOK_COMMAND = (
    "if command -v aea >/dev/null 2>&1; then aea hook claude; "
    "else python3 -P -m aea hook claude; fi; rc=$?; "
    'if [ "$rc" -ne 0 ] && [ "$rc" -ne 2 ]; then '
    "echo 'AEA policy hook could not run, so the edit was blocked. Install aea, or remove its "
    "PreToolUse entry from .claude/settings.json.' >&2; rc=2; fi; exit \"$rc\""
)


def is_aea_hook_entry(entry: Any) -> bool:
    """True for a PreToolUse entry that contains only AEA hook commands."""
    if not isinstance(entry, dict) or not isinstance(entry.get("hooks"), list):
        return False
    commands = [str(h.get("command", "")) for h in entry["hooks"] if isinstance(h, dict)]
    return bool(commands) and all(
        HOOK_MARKER in command or _LEGACY_MARKER in command for command in commands
    )


def _repo_root(path: Path) -> Path | None:
    """Nearest ancestor holding a .git entry (directory, or file for a linked worktree)."""
    for parent in path.parents:
        if os.path.lexists(parent / ".git"):
            return parent
    return None


def _decide(target: Path, project: Path) -> tuple[AuthorityDecision, str]:
    """Classify one absolute path. Files outside the project are left to Claude Code."""
    root = _repo_root(target)
    if root is None or not (root.is_relative_to(project) or project.is_relative_to(root)):
        return AuthorityDecision.ALLOWED, str(target)

    rel = target.relative_to(root)
    if ".git" in rel.parts:
        return AuthorityDecision.FORBIDDEN, rel.as_posix()
    if rel.parts[:2] == (".aea", "runs"):
        # Stage artifacts are written here by the agent; the run state is AEA's own record.
        is_state = rel.name.startswith(("state.json", "run.lock"))
        return (
            AuthorityDecision.FORBIDDEN if is_state else AuthorityDecision.ALLOWED
        ), rel.as_posix()

    try:
        base_sha: str | None = resolve_git_identity(root)[0]
    except SnapshotError:
        base_sha = None  # no commit yet, hence no project policy
    policy = load_authority_policy(root, base_sha=base_sha)
    return classify_path(rel.as_posix(), policy), rel.as_posix()


_STRICTNESS = {
    AuthorityDecision.ALLOWED: 0,
    AuthorityDecision.APPROVAL_REQUIRED: 1,
    AuthorityDecision.FORBIDDEN: 2,
}


def run_claude_hook(payload_text: str) -> tuple[int, str, str]:
    """Return (exit code, stdout, stderr) for a Claude Code PreToolUse payload."""
    try:
        payload = json.loads(payload_text)
        tool_input = payload["tool_input"]
        raw_path = tool_input.get("file_path") or tool_input["notebook_path"]
        cwd = Path(payload.get("cwd") or Path.cwd())
        project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd).resolve()

        # Judge both the path as written and where symlinks lead; the stricter answer wins.
        lexical = Path(os.path.normpath(cwd / raw_path))
        written = lexical.parent.resolve() / lexical.name
        decision, shown = max(
            (_decide(p, project) for p in (written, lexical.resolve())),
            key=lambda item: _STRICTNESS[item[0]],
        )
    except Exception as exc:  # noqa: BLE001 - an unreadable request must not be let through
        return BLOCK, "", f"AEA policy hook failed, so the edit was blocked: {exc}"

    if decision == AuthorityDecision.FORBIDDEN:
        return BLOCK, "", f"AEA policy forbids editing '{shown}'. Do not work around this."
    if decision == AuthorityDecision.APPROVAL_REQUIRED:
        output = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": f"AEA policy requires approval to edit '{shown}'.",
            }
        }
        return 0, json.dumps(output), ""
    return 0, "", ""
