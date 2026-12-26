"""Default-deny authority and diff-scope gate."""

from __future__ import annotations

import fnmatch
import posixpath
import subprocess
from pathlib import Path
from typing import Any

import yaml

from aea.models import AuthorityDecision, Finding, GateResult, snapshot_unavailable
from aea.snapshot import ChangeSnapshot, SnapshotError, capture_uncommitted


class AuthorityPolicyError(ValueError):
    """Raised when authority.yaml is malformed or untrusted."""


DEFAULT_POLICY: dict[str, list[str]] = {
    "forbidden": [
        "*.jks",
        "*.keystore",
        "*.p12",
        "*.pem",
        "*.key",
        "keystore.properties",
        "**/keystore.properties",
        "local.properties",
        "google-services.json",
        "**/google-services.json",
        "GoogleService-Info.plist",
        ".env",
        ".env.*",
        ".git/**",
        ".aea/authority.yaml",
        "suite/rules/authority.yaml",
    ],
    "approval_required": [
        "gradle/libs.versions.toml",
        "**/build.gradle",
        "**/build.gradle.kts",
        "build.gradle",
        "build.gradle.kts",
        "settings.gradle",
        "settings.gradle.kts",
        "gradle.properties",
        "gradlew",
        "gradlew.bat",
        "gradle/wrapper/**",
        "**/AndroidManifest.xml",
        "AndroidManifest.xml",
        ".github/**",
        ".agents/**",
        ".claude/**",
        ".codex/**",
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
    ],
    "allowed": [
        "**/src/**/*.kt",
        "src/**/*.kt",
        "**/src/**/*.java",
        "src/**/*.java",
        "**/res/**",
        "res/**",
        "*.md",
        "**/*.md",
    ],
}


def normalize_rel_path(raw_path: str) -> str:
    """Normalize a candidate relative path and reject escapes or absolute paths."""
    if not raw_path or "\x00" in raw_path:
        raise ValueError(f"Invalid path: {raw_path!r}")
    replaced = raw_path.replace("\\", "/")
    if replaced.startswith("/"):
        raise ValueError(f"Absolute path not permitted: {raw_path!r}")
    norm = posixpath.normpath(replaced)
    if norm in ("", ".") or norm == ".." or norm.startswith("../"):
        raise ValueError(f"Path escape not permitted: {raw_path!r}")
    return norm


POLICY_PATH = ".aea/authority.yaml"
_POLICY_KEYS = ("forbidden", "approval_required", "allowed")


def _validate_policy_schema(data: Any) -> dict[str, list[str]]:
    if not isinstance(data, dict):
        raise AuthorityPolicyError("Authority policy must be a YAML mapping.")
    unknown_keys = {str(k) for k in data} - set(_POLICY_KEYS)
    if unknown_keys:
        raise AuthorityPolicyError(f"Unknown keys in authority policy: {sorted(unknown_keys)}")

    validated: dict[str, list[str]] = {}
    for key, val in data.items():
        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
            raise AuthorityPolicyError(
                f"Authority policy '{key}' must be a list of non-empty pattern strings."
            )
        validated[key] = list(val)
    return validated


def _read_project_policy(repo_path: Path, base_sha: str) -> dict[str, list[str]] | None:
    """Read the project policy as committed at base_sha, or None when there is none."""
    # The policy sits next to the project, which may be a subdirectory of the repository.
    prefix = _git_text(["rev-parse", "--show-prefix"], repo_path)
    if prefix is None:
        raise AuthorityPolicyError(f"Cannot read the trusted policy: '{repo_path}' is not a repo.")
    for candidate in dict.fromkeys((f"{prefix}{POLICY_PATH}", POLICY_PATH)):
        listed = _git_text(["ls-tree", "--full-tree", base_sha, "--", candidate], repo_path)
        if listed is None:
            raise AuthorityPolicyError(f"Cannot read the trusted policy at commit {base_sha}.")
        if not listed:
            continue
        text = _git_text(["cat-file", "blob", f"{base_sha}:{candidate}"], repo_path)
        if text is None:
            raise AuthorityPolicyError(f"Cannot read {candidate} at commit {base_sha}.")
        try:
            loaded = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise AuthorityPolicyError(
                f"Invalid YAML in {candidate} at commit {base_sha}: {exc}"
            ) from exc
        return _validate_policy_schema(loaded)
    return None


def _git_text(args: list[str], cwd: Path) -> str | None:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, check=False)
    if res.returncode != 0:
        return None
    text = res.stdout.decode("utf-8", errors="replace")
    return text if args[0] == "cat-file" else text.strip("\n")


def load_authority_policy(repo_path: Path, base_sha: str | None = None) -> dict[str, list[str]]:
    """Return the built-in policy tightened by the project policy committed at base_sha.

    The project policy is only ever read from the base commit, never from a working tree, and it
    can only make the result stricter: its `forbidden` and `approval_required` patterns are added
    to the built-in ones, and a path is allowed only if the built-in policy and the project's
    `allowed` list (when given) both allow it.
    """
    policy = {key: list(DEFAULT_POLICY[key]) for key in _POLICY_KEYS}
    project = _read_project_policy(repo_path, base_sha) if base_sha else None
    if project is None:
        return policy
    for key in ("forbidden", "approval_required"):
        policy[key] = list(dict.fromkeys([*policy[key], *project.get(key, [])]))
    if "allowed" in project:
        policy["project_allowed"] = project["allowed"]
    return policy


def _matches_any(norm: str, patterns: list[str]) -> bool:
    name = posixpath.basename(norm)
    for pattern in patterns:
        candidates = [pattern]
        if "**/" in pattern:
            candidates.append(pattern.replace("**/", ""))
        for cand in candidates:
            if fnmatch.fnmatch(norm, cand):
                return True
            if "/" not in cand and fnmatch.fnmatch(name, cand):
                return True
    return False


def classify_path(rel_path: str, policy: dict[str, list[str]]) -> AuthorityDecision:
    """Default-deny classifier: forbidden > approval_required > allowed > approval_required."""
    try:
        norm = normalize_rel_path(rel_path)
    except ValueError:
        return AuthorityDecision.FORBIDDEN

    if _matches_any(norm, policy.get("forbidden", [])):
        return AuthorityDecision.FORBIDDEN
    if _matches_any(norm, policy.get("approval_required", [])):
        return AuthorityDecision.APPROVAL_REQUIRED
    if _matches_any(norm, policy.get("allowed", [])) and (
        "project_allowed" not in policy or _matches_any(norm, policy["project_allowed"])
    ):
        return AuthorityDecision.ALLOWED
    # Default-deny for unknown paths (including dotfiles not explicitly allowed)
    return AuthorityDecision.APPROVAL_REQUIRED


def run_authority_gate(
    worktree_path: Path,
    approvals: list[str] | None = None,
    changed_files: list[str] | None = None,
    snapshot: ChangeSnapshot | None = None,
) -> GateResult:
    """Audit changed files against default-deny authority boundaries.

    The project policy comes from the snapshot's base commit. Without a snapshot or an explicit
    file list, everything not yet committed is audited against HEAD.
    """
    if snapshot is None and changed_files is None:
        try:
            snapshot = capture_uncommitted(worktree_path)
        except SnapshotError as exc:
            return snapshot_unavailable("authority", exc)

    if changed_files is not None:
        files = list(changed_files)
    else:
        assert snapshot is not None
        files = sorted(
            {*snapshot.changed_files, *(p for pair in snapshot.renamed_files for p in pair)}
        )

    try:
        policy = load_authority_policy(
            worktree_path,
            base_sha=snapshot.base_sha if snapshot else None,
        )
    except AuthorityPolicyError as exc:
        return GateResult(
            gate="authority",
            passed=False,
            status="failed",
            summary=f"Authority policy error (fail-closed): {exc}",
            findings=[Finding(severity="error", message=str(exc), rule="authority.invalid_policy")],
            evidence={
                "checked_files": files,
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            },
        )

    approvals_set = set(approvals or [])
    forbidden_hits: list[str] = []
    approval_hits: list[str] = []
    findings: list[Finding] = []

    for f in files:
        decision = classify_path(f, policy)
        if decision == AuthorityDecision.FORBIDDEN:
            forbidden_hits.append(f)
            findings.append(
                Finding(
                    severity="error",
                    message=f"Forbidden path modified: {f}",
                    file=f,
                    rule="authority.forbidden",
                )
            )
        elif decision == AuthorityDecision.APPROVAL_REQUIRED and f not in approvals_set:
            approval_hits.append(f)
            findings.append(
                Finding(
                    severity="warning",
                    message=f"Human approval required for: {f}",
                    file=f,
                    rule="authority.approval_required",
                )
            )

    if forbidden_hits:
        return GateResult(
            gate="authority",
            passed=False,
            status="failed",
            summary=f"Forbidden files modified: {', '.join(forbidden_hits)}",
            findings=findings,
            evidence={
                "forbidden_files": forbidden_hits,
                "checked_files": files,
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            },
        )

    if approval_hits:
        return GateResult(
            gate="authority",
            passed=False,
            status="approval_required",
            summary=f"Approval required for: {', '.join(approval_hits)}",
            findings=findings,
            evidence={
                "approval_required_files": approval_hits,
                "checked_files": files,
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            },
        )

    return GateResult(
        gate="authority",
        passed=True,
        status="passed",
        summary=f"Authority check passed ({len(files)} changed file(s) audited).",
        evidence={
            "checked_files": files,
            "candidate_hash": snapshot.candidate_hash if snapshot else None,
        },
    )
