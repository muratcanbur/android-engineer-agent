"""Conventions and anti-check-weakening gate."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from aea.models import Finding, GateResult
from aea.snapshot import ChangeSnapshot

_WEAKENING_PATTERNS: list[tuple[str, re.Pattern[str], str]] = [
    (
        "conventions.no_ignored_tests",
        re.compile(r"@(?:Ignore|Disabled)\b"),
        "Do not disable tests with @Ignore or @Disabled without trusted approval.",
    ),
    (
        "conventions.no_lint_suppression",
        re.compile(r"@Suppress(?:Lint)?\s*\("),
        "Avoid adding @Suppress/@SuppressLint without trusted explicit justification.",
    ),
]

_TEST_ANNOTATION_RE = re.compile(r"@Test\b")


def _is_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/")
    return (
        norm.endswith(("Test.kt", "Tests.kt", "Test.java", "Spec.kt"))
        or "/src/test/" in f"/{norm}"
        or "/src/androidTest/" in f"/{norm}"
    )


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
    approvals: list[str] | None = None,
    justified_suppressions: dict[str, str] | None = None,
) -> GateResult:
    """Verify conventions discovery and ensure no unapproved check/test weakening was added."""
    convention_files = discover_convention_files(worktree_path)
    approvals_set = set(approvals or [])
    justifications = dict(justified_suppressions or {})

    if diff_text is not None:
        effective_diff = diff_text
    elif snapshot is not None:
        effective_diff = snapshot.diff_text
    else:
        res = subprocess.run(
            [
                "git",
                "-c",
                "diff.noprefix=false",
                "-c",
                "diff.mnemonicPrefix=false",
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "-U0",
                "HEAD",
            ],
            cwd=worktree_path,
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return GateResult(
                gate="conventions",
                passed=False,
                status="unavailable",
                summary=f"Git diff failed in conventions gate: {res.stderr.strip()}",
                findings=[
                    Finding(
                        severity="error",
                        message="Failed to inspect git diff in conventions gate.",
                        rule="conventions.git_error",
                    )
                ],
                evidence={"convention_files": convention_files},
            )
        effective_diff = res.stdout

    findings: list[Finding] = []
    justified_records: list[dict[str, str]] = []

    deleted_files: set[str] = set(snapshot.deleted_files) if snapshot is not None else set()
    current_file: str | None = None
    prev_old_file: str | None = None
    removed_tests: dict[str, int] = {}
    added_tests: dict[str, int] = {}

    for raw in effective_diff.splitlines():
        if raw.startswith("--- a/"):
            prev_old_file = raw[6:]
            continue
        if raw.startswith("+++ /dev/null"):
            if prev_old_file:
                deleted_files.add(prev_old_file)
            current_file = None
            continue
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            line = raw[1:]
            if current_file and _TEST_ANNOTATION_RE.search(line):
                added_tests[current_file] = added_tests.get(current_file, 0) + 1
            for rule_id, pattern, msg in _WEAKENING_PATTERNS:
                if pattern.search(line):
                    if rule_id == "conventions.no_lint_suppression":
                        reason = (
                            justifications.get(current_file or "")
                            or justifications.get(rule_id)
                            or (
                                "trusted_operator_approval"
                                if current_file in approvals_set
                                else ""
                            )
                        )
                        if reason.strip():
                            justified_records.append(
                                {"file": current_file or "", "rule": rule_id, "reason": reason}
                            )
                            continue
                    elif current_file and current_file in approvals_set:
                        justified_records.append(
                            {
                                "file": current_file,
                                "rule": rule_id,
                                "reason": "trusted_operator_approval",
                            }
                        )
                        continue
                    findings.append(
                        Finding(
                            severity="error",
                            message=msg,
                            file=current_file,
                            rule=rule_id,
                        )
                    )
        elif raw.startswith("-") and not raw.startswith("---"):
            line = raw[1:]
            target_f = current_file or prev_old_file
            if target_f and _TEST_ANNOTATION_RE.search(line):
                removed_tests[target_f] = removed_tests.get(target_f, 0) + 1

    for dfile in sorted(deleted_files):
        if _is_test_path(dfile) and dfile not in approvals_set:
            findings.append(
                Finding(
                    severity="error",
                    message=f"Test file deleted without approval: {dfile}",
                    file=dfile,
                    rule="conventions.deleted_test_file",
                )
            )

    for fpath, rem_cnt in sorted(removed_tests.items()):
        if fpath in deleted_files or fpath in approvals_set:
            continue
        add_cnt = added_tests.get(fpath, 0)
        if rem_cnt > add_cnt and _is_test_path(fpath):
            findings.append(
                Finding(
                    severity="error",
                    message=(
                        f"Test case(s) removed in {fpath} "
                        f"({rem_cnt} @Test removed, {add_cnt} added) without approval."
                    ),
                    file=fpath,
                    rule="conventions.deleted_test_case",
                )
            )

    if findings:
        return GateResult(
            gate="conventions",
            passed=False,
            status="failed",
            summary=f"Conventions gate failed: {len(findings)} check-weakening pattern(s) found.",
            findings=findings,
            evidence={
                "convention_files": convention_files,
                "justified_suppressions": justified_records,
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
            "justified_suppressions": justified_records,
            "candidate_hash": snapshot.candidate_hash if snapshot else None,
        },
    )
