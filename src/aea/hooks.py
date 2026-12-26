"""Runtime hook evaluators (e.g., Claude Code PreToolUse)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from aea.gates.authority_gate import (
    AuthorityPolicyError,
    classify_path,
    load_authority_policy,
)
from aea.models import AuthorityDecision
from aea.paths import is_within_root, normalize_rel_path


def _hook_output(decision: str, reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision,
            "permissionDecisionReason": reason,
        }
    }


def evaluate_pre_tool_use_hook(
    stdin_text: str,
    repo_hint: Path | None = None,
) -> tuple[int, dict[str, Any], str]:
    """Evaluate a Claude Code PreToolUse hook payload against trusted authority policy.

    Fails closed (exit code 2, permissionDecision='deny') on malformed input,
    invalid authority policy, outside-repository targets, forbidden paths, or
    unapproved protected paths.
    """
    if not stdin_text or not stdin_text.strip():
        reason = "Empty PreToolUse hook input; failing closed."
        return 2, _hook_output("deny", reason), reason

    try:
        payload = json.loads(stdin_text)
    except json.JSONDecodeError as exc:
        reason = f"Malformed PreToolUse hook JSON: {exc}; failing closed."
        return 2, _hook_output("deny", reason), reason

    if not isinstance(payload, dict):
        reason = "PreToolUse hook payload must be a JSON object; failing closed."
        return 2, _hook_output("deny", reason), reason

    raw_cwd = payload.get("cwd")
    if isinstance(raw_cwd, str) and raw_cwd.strip() and Path(raw_cwd).is_dir():
        repo_root = Path(raw_cwd).resolve()
    else:
        repo_root = (repo_hint or Path.cwd()).resolve()

    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        reason = "Missing or invalid tool_input in PreToolUse payload; failing closed."
        return 2, _hook_output("deny", reason), reason

    raw_target = (
        tool_input.get("file_path")
        or tool_input.get("notebook_path")
        or tool_input.get("path")
    )
    if not isinstance(raw_target, str) or not raw_target.strip():
        reason = "Missing target file_path in PreToolUse tool_input; failing closed."
        return 2, _hook_output("deny", reason), reason

    candidate = Path(raw_target)
    resolved_target = (
        candidate.resolve() if candidate.is_absolute() else (repo_root / candidate).resolve()
    )
    if not is_within_root(resolved_target, repo_root):
        reason = f"Forbidden path outside repository root: {raw_target}"
        return 2, _hook_output("deny", reason), reason

    rel_path = normalize_rel_path(resolved_target.relative_to(repo_root).as_posix())

    try:
        policy = load_authority_policy(repo_root)
    except AuthorityPolicyError as exc:
        reason = f"Invalid authority policy ({exc}); failing closed."
        return 2, _hook_output("deny", reason), reason

    decision = classify_path(rel_path, policy)
    if decision == AuthorityDecision.FORBIDDEN:
        reason = f"Forbidden path under trusted authority policy: {rel_path}"
        return 2, _hook_output("deny", reason), reason
    if decision == AuthorityDecision.APPROVAL_REQUIRED:
        reason = (
            f"Protected path requires human approval under authority policy: {rel_path}. "
            "Run 'aea approve' via trusted TTY or adjust scope."
        )
        return 2, _hook_output("deny", reason), reason

    reason = f"Allowed path under authority policy: {rel_path}"
    return 0, _hook_output("allow", reason), ""
