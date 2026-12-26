"""Conventions and anti-check-weakening gate."""

from __future__ import annotations

import re
from pathlib import Path

from aea.models import Finding, GateResult, snapshot_unavailable
from aea.snapshot import ChangeSnapshot, SnapshotError, capture_uncommitted

_WEAKENING_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "conventions.no_ignored_tests",
        re.compile(r"@Ignore\b"),
        "Do not disable tests with @Ignore to pass gates.",
    ),
    (
        "conventions.no_lint_suppression",
        re.compile(r"@Suppress(?:Lint)?\s*\("),
        "Avoid adding @Suppress/@SuppressLint without explicit justification.",
    ),
]


def discover_convention_files(worktree_path: Path) -> list[str]:
    """Return relative paths of project convention files found in the repository."""
    candidates = [
        "AGENTS.md",
        "CLAUDE.md",
        "GEMINI.md",
        "CONTRIBUTING.md",
        ".editorconfig",
        "detekt.yml",
        "config/detekt/detekt.yml",
    ]
    return [c for c in candidates if (worktree_path / c).exists()]


def run_conventions_gate(
    worktree_path: Path,
    diff_text: str | None = None,
    snapshot: ChangeSnapshot | None = None,
) -> GateResult:
    """Verify conventions discovery and ensure no check-weakening patterns were added."""
    convention_files = discover_convention_files(worktree_path)
    added: list[tuple[str | None, str]] = []
    if diff_text is not None:
        current_file: str | None = None
        for raw in diff_text.splitlines():
            if raw.startswith("+++ b/"):
                current_file = raw[6:]
            elif raw.startswith("+") and not raw.startswith("+++"):
                added.append((current_file, raw[1:]))
    else:
        if snapshot is None:
            try:
                snapshot = capture_uncommitted(worktree_path)
            except SnapshotError as exc:
                return snapshot_unavailable("conventions", exc)
        added = [(f, text) for f, lines in snapshot.added_lines.items() for _, text in lines]

    findings: list[Finding] = []
    for file, line in added:
        for rule_id, pattern, msg in _WEAKENING_PATTERNS:
            if pattern.search(line):
                findings.append(Finding(severity="error", message=msg, file=file, rule=rule_id))

    if findings:
        return GateResult(
            gate="conventions",
            passed=False,
            status="failed",
            summary=f"Conventions gate failed: {len(findings)} check-weakening pattern(s) found.",
            findings=findings,
            evidence={
                "convention_files": convention_files,
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            },
        )

    return GateResult(
        gate="conventions",
        passed=True,
        status="passed",
        summary=(
            f"Conventions gate passed ({len(convention_files)} convention file(s) discovered)."
        ),
        evidence={
            "convention_files": convention_files,
            "candidate_hash": snapshot.candidate_hash if snapshot else None,
        },
    )
