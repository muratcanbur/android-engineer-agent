"""Default-deny authority and diff-scope gate."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import posixpath
from pathlib import Path
from typing import Any

import yaml

from aea.models import AuthorityDecision, Finding, GateResult, changes_unavailable
from aea.paths import normalize_rel_path
from aea.snapshot import (
    ChangeSnapshot,
    SnapshotError,
    capture_uncommitted,
    diff_branch_history,
)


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


# normalize_rel_path is imported from aea.paths and re-exported for callers.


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


def _dedupe(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def load_trusted_base_policy() -> dict[str, list[str]]:
    """Load the package-trusted baseline authority policy independently of target repos."""
    pkg_policy = Path(__file__).resolve().parents[3] / "suite" / "rules" / "authority.yaml"
    if pkg_policy.exists():
        try:
            loaded = yaml.safe_load(pkg_policy.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise AuthorityPolicyError(f"Invalid YAML in {pkg_policy}: {exc}") from exc
        return _validate_policy_schema(loaded)
    return {k: list(v) for k, v in DEFAULT_POLICY.items()}


def _merge_tightening_policy(
    base: dict[str, list[str]],
    repo: dict[str, list[str]],
) -> dict[str, list[str]]:
    """Merge a target-repo policy so it may only tighten (never weaken) the trusted base."""
    base_restricted = set(base.get("forbidden", [])) | set(base.get("approval_required", []))
    repo_restricted = set(repo.get("forbidden", [])) | set(repo.get("approval_required", []))
    conflicts = set(repo.get("allowed", [])) & (base_restricted | repo_restricted)
    if conflicts:
        raise AuthorityPolicyError(
            "Conflicting authority policy: 'allowed' cannot overlap with "
            f"forbidden/approval_required patterns {sorted(conflicts)}."
        )
    return {
        "forbidden": _dedupe([*base.get("forbidden", []), *repo.get("forbidden", [])]),
        "approval_required": _dedupe(
            [*base.get("approval_required", []), *repo.get("approval_required", [])]
        ),
        "allowed": list(base.get("allowed", [])),
        "_repo_allowed": list(repo.get("allowed", [])),
    }


def compute_policy_digest(policy: dict[str, Any]) -> str:
    """Return a deterministic SHA-256 digest of the effective authority policy."""
    return hashlib.sha256(json.dumps(policy, sort_keys=True).encode("utf-8")).hexdigest()


def load_authority_policy(
    worktree_path: Path,
    trusted_repo_path: Path | None = None,
    candidate_changed_files: set[str] | None = None,
) -> dict[str, list[str]]:
    """Load trusted base policy and optionally tighten with target-repo .aea/authority.yaml."""
    changed = candidate_changed_files or set()
    base = load_trusted_base_policy()

    repo_policy_path: Path | None = None
    if trusted_repo_path is not None:
        cand = trusted_repo_path / ".aea" / "authority.yaml"
        if cand.exists():
            repo_policy_path = cand
    elif ".aea/authority.yaml" not in changed:
        cand = worktree_path / ".aea" / "authority.yaml"
        if cand.exists():
            repo_policy_path = cand

    if repo_policy_path is not None:
        try:
            loaded = yaml.safe_load(repo_policy_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise AuthorityPolicyError(f"Invalid YAML in {repo_policy_path}: {exc}") from exc
        repo_policy = _validate_policy_schema(loaded)
        return _merge_tightening_policy(base, repo_policy)

    return base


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
        if "_repo_allowed" in policy and not _matches_any(norm, policy["_repo_allowed"]):
            return AuthorityDecision.APPROVAL_REQUIRED
        return AuthorityDecision.ALLOWED
    # Default-deny for unknown paths (including dotfiles not explicitly allowed)
    return AuthorityDecision.APPROVAL_REQUIRED


def run_authority_gate(
    worktree_path: Path,
    approvals: list[str] | None = None,
    changed_files: list[str] | None = None,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
) -> GateResult:
    """Audit changed files against default-deny authority boundaries."""
    if changed_files is None and snapshot is None:
        try:
            snapshot = capture_uncommitted(worktree_path)
        except SnapshotError as exc:
            return changes_unavailable("authority", exc)

    if changed_files is not None:
        files = list(changed_files)
    else:
        assert snapshot is not None
        all_paths = list(snapshot.changed_files)
        for old_p, new_p in snapshot.renamed_files:
            all_paths.extend([old_p, new_p])
        files = sorted(set(all_paths))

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

    if snapshot is not None and snapshot.base_sha and changed_files is None:
        try:
            history = diff_branch_history(Path(snapshot.worktree_path), snapshot.base_sha)
        except SnapshotError as exc:
            return changes_unavailable("authority", exc)
        for commit, diff in history:
            for f in sorted({*diff.changed, *(old for old, _ in diff.renamed)}):
                if f in forbidden_hits or classify_path(f, policy) != AuthorityDecision.FORBIDDEN:
                    continue
                forbidden_hits.append(f)
                findings.append(
                    Finding(
                        severity="error",
                        message=f"Forbidden path in branch history (commit {commit[:12]}): {f}",
                        file=f,
                        rule="authority.forbidden_history",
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
