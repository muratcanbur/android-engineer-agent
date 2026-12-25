"""Default-deny authority and diff-scope gate."""

from __future__ import annotations

import fnmatch
import posixpath
import subprocess
from pathlib import Path
from typing import Any

import yaml

from aea.models import AuthorityDecision, Finding, GateResult
from aea.snapshot import ChangeSnapshot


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


def _validate_policy_schema(data: Any) -> dict[str, list[str]]:
    if not isinstance(data, dict):
        raise AuthorityPolicyError("Authority policy must be a YAML mapping.")
    allowed_keys = {"forbidden", "approval_required", "allowed"}
    unknown_keys = set(data.keys()) - allowed_keys
    if unknown_keys:
        raise AuthorityPolicyError(f"Unknown keys in authority policy: {sorted(unknown_keys)}")

    validated: dict[str, list[str]] = {}
    for key in allowed_keys:
        val = data.get(key)
        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
            raise AuthorityPolicyError(
                f"Authority policy '{key}' must be a list of non-empty pattern strings."
            )
        validated[key] = list(val)
    return validated


def load_authority_policy(
    worktree_path: Path,
    trusted_repo_path: Path | None = None,
    candidate_changed_files: set[str] | None = None,
) -> dict[str, list[str]]:
    """Load and schema-validate authority.yaml from a trusted source outside candidate changes."""
    changed = candidate_changed_files or set()
    pkg_policy = Path(__file__).resolve().parents[3] / "suite" / "rules" / "authority.yaml"

    candidates: list[Path] = []
    if trusted_repo_path is not None:
        candidates.append(trusted_repo_path / ".aea" / "authority.yaml")
        candidates.append(trusted_repo_path / "suite" / "rules" / "authority.yaml")
    else:
        if ".aea/authority.yaml" not in changed:
            candidates.append(worktree_path / ".aea" / "authority.yaml")
        if "suite/rules/authority.yaml" not in changed:
            candidates.append(worktree_path / "suite" / "rules" / "authority.yaml")
    if pkg_policy.exists():
        candidates.append(pkg_policy)

    for candidate in candidates:
        if candidate.exists():
            try:
                loaded = yaml.safe_load(candidate.read_text(encoding="utf-8"))
            except yaml.YAMLError as exc:
                raise AuthorityPolicyError(f"Invalid YAML in {candidate}: {exc}") from exc
            return _validate_policy_schema(loaded)
    return DEFAULT_POLICY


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
    if _matches_any(norm, policy.get("allowed", [])):
        return AuthorityDecision.ALLOWED
    # Default-deny for unknown paths (including dotfiles not explicitly allowed)
    return AuthorityDecision.APPROVAL_REQUIRED


def _changed_files(worktree_path: Path) -> list[str]:
    res = subprocess.run(
        ["git", "status", "--porcelain", "-uall"],
        cwd=worktree_path,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return []
    files: list[str] = []
    for line in res.stdout.splitlines():
        if len(line) > 3:
            path_part = line[3:].strip()
            if " -> " in path_part:
                old_p, new_p = path_part.split(" -> ", 1)
                files.extend([old_p.strip(), new_p.strip()])
            else:
                files.append(path_part)
    return files


def run_authority_gate(
    worktree_path: Path,
    approvals: list[str] | None = None,
    changed_files: list[str] | None = None,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
) -> GateResult:
    """Audit changed files against default-deny authority boundaries."""
    if changed_files is not None:
        files = list(changed_files)
    elif snapshot is not None:
        all_paths = list(snapshot.changed_files)
        for old_p, new_p in snapshot.renamed_files:
            all_paths.extend([old_p, new_p])
        files = sorted(set(all_paths))
    else:
        files = _changed_files(worktree_path)

    try:
        policy = load_authority_policy(
            worktree_path,
            trusted_repo_path=trusted_repo_path,
            candidate_changed_files=set(files),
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
