"""Authority and diff-scope gate."""

from __future__ import annotations

import fnmatch
import subprocess
from pathlib import Path
from typing import Any

import yaml

from aea.models import AuthorityDecision, Finding, GateResult

DEFAULT_POLICY: dict[str, list[str]] = {
    "forbidden": [
        "*.jks",
        "*.keystore",
        "**/keystore.properties",
        "**/*.p12",
        ".git/**",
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
        "**/AndroidManifest.xml",
        "AndroidManifest.xml",
        ".github/workflows/**",
    ],
    "allowed": [
        "**/src/**",
        "src/**",
        "**/res/**",
        "*.md",
        "**/*.md",
    ],
}


def load_authority_policy(worktree_path: Path) -> dict[str, list[str]]:
    """Load authority.yaml from workspace or fall back to built-in policy."""
    for candidate in (
        worktree_path / ".aea" / "authority.yaml",
        worktree_path / "suite" / "rules" / "authority.yaml",
    ):
        if candidate.exists():
            data: Any = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
            return {
                "forbidden": list(data.get("forbidden", DEFAULT_POLICY["forbidden"])),
                "approval_required": list(
                    data.get("approval_required", DEFAULT_POLICY["approval_required"])
                ),
                "allowed": list(data.get("allowed", DEFAULT_POLICY["allowed"])),
            }
    return DEFAULT_POLICY


def classify_path(rel_path: str, policy: dict[str, list[str]]) -> AuthorityDecision:
    """Classify a relative path against the authority policy."""
    norm = rel_path.lstrip("./")
    for pattern in policy.get("forbidden", []):
        if fnmatch.fnmatch(norm, pattern) or fnmatch.fnmatch(Path(norm).name, pattern):
            return AuthorityDecision.FORBIDDEN
    for pattern in policy.get("approval_required", []):
        if fnmatch.fnmatch(norm, pattern) or fnmatch.fnmatch(Path(norm).name, pattern):
            return AuthorityDecision.APPROVAL_REQUIRED
    return AuthorityDecision.ALLOWED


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
                path_part = path_part.split(" -> ", 1)[1].strip()
            files.append(path_part)
    return files


def run_authority_gate(
    worktree_path: Path,
    approvals: list[str] | None = None,
    changed_files: list[str] | None = None,
) -> GateResult:
    """Audit changed files against authority boundaries."""
    policy = load_authority_policy(worktree_path)
    approvals_set = set(approvals or [])
    files = changed_files if changed_files is not None else _changed_files(worktree_path)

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
            evidence={"forbidden_files": forbidden_hits, "checked_files": files},
        )

    if approval_hits:
        return GateResult(
            gate="authority",
            passed=False,
            status="approval_required",
            summary=f"Approval required for: {', '.join(approval_hits)}",
            findings=findings,
            evidence={"approval_required_files": approval_hits, "checked_files": files},
        )

    return GateResult(
        gate="authority",
        passed=True,
        status="passed",
        summary=f"Authority check passed ({len(files)} changed file(s) audited).",
        evidence={"checked_files": files},
    )
