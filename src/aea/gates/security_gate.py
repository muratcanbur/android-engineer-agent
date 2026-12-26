"""Static security diff scanner for Android Kotlin/Java/XML changes."""

from __future__ import annotations

import re
from pathlib import Path

from aea.models import Finding, GateResult, changes_unavailable
from aea.snapshot import (
    ChangeSnapshot,
    SnapshotError,
    capture_uncommitted,
    diff_branch_history,
)
from aea.verification.scanners import scan_line_for_secrets

_BINARY_ASSET_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".gif",
    ".ico",
    ".jar",
    ".aar",
    ".so",
    ".dex",
    ".class",
    ".ttf",
    ".otf",
    ".woff",
    ".woff2",
    ".zip",
}

_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "security.exported_without_permission",
        re.compile(r'android:exported\s*=\s*["\']true["\']'),
        "Component sets android:exported=\"true\"; verify intent validation or android:permission.",
    ),
    (
        "security.webview_js_enabled",
        re.compile(r"javaScriptEnabled\s*=\s*true|setJavaScriptEnabled\s*\(\s*true\s*\)"),
        "WebView JavaScript enabled; ensure untrusted URLs/interfaces are restricted.",
    ),
    (
        "security.sensitive_logging",
        re.compile(
            r"""Log\.[dvie]\s*\([^)]*(?:password|token|secret|authorization|ssn)""",
            re.IGNORECASE,
        ),
        "Potential logging of sensitive credential/PII via android.util.Log.",
    ),
    (
        "security.world_readable_mode",
        re.compile(r"MODE_WORLD_READABLE|MODE_WORLD_WRITEABLE"),
        "Deprecated world-readable/writable file mode detected.",
    ),
]


# Rules that only make sense in some files, by file name ending.
_FILE_RULES: list[tuple[tuple[str, ...], str, re.Pattern[str], str]] = [
    (
        (".xml",),
        "security.cleartext_traffic",
        re.compile(r"""(?:usesCleartextTraffic|cleartextTrafficPermitted)\s*=\s*["']true["']"""),
        "Unencrypted HTTP traffic is allowed.",
    ),
    (
        (".gradle", ".gradle.kts", ".versions.toml"),
        "security.insecure_url",
        re.compile(r"""["']http://(?!localhost\b|127\.0\.0\.1\b|10\.0\.2\.2\b)"""),
        "Unencrypted http:// address in a build file.",
    ),
]


def _is_exempt(rel_file: str) -> bool:
    return (
        rel_file.endswith(("Test.kt", "Tests.kt", "Test.java"))
        or Path(rel_file).suffix.lower() in _BINARY_ASSET_EXTS
    )


def _read_scannable_lines(
    worktree_path: Path,
    rel_file: str,
) -> tuple[list[tuple[int, str]] | None, str | None]:
    """Read file content for scanning; fail closed on unreadable or binary input."""
    full = worktree_path / rel_file
    if full.is_symlink():
        return None, None
    if not full.exists() or not full.is_file():
        return None, None
    try:
        raw = full.read_bytes()
    except OSError as exc:
        return None, f"Unreadable file '{rel_file}': {exc}"
    if b"\x00" in raw:
        return None, f"Binary/NUL bytes in '{rel_file}' cannot be scanned."
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        return None, f"Non-UTF-8 content in '{rel_file}': {exc}"
    return [(idx + 1, ln) for idx, ln in enumerate(text.split("\n"))], None


def run_security_gate(
    worktree_path: Path,
    added_lines: dict[str, list[tuple[int, str]]] | None = None,
    snapshot: ChangeSnapshot | None = None,
) -> GateResult:
    """Scan added lines in git diff or canonical snapshot for security anti-patterns."""
    findings: list[Finding] = []
    if added_lines is not None:
        by_file = added_lines
        expected_files: list[str] = []
    else:
        if snapshot is None:
            try:
                snapshot = capture_uncommitted(worktree_path)
            except SnapshotError as exc:
                return changes_unavailable("security", exc)
        worktree_path = Path(snapshot.worktree_path)
        by_file = {k: list(v) for k, v in snapshot.added_lines.items()}
        deleted_set = set(snapshot.deleted_files)
        expected_files = [f for f in snapshot.changed_files if f not in deleted_set]

    for rel_file in expected_files:
        if _is_exempt(rel_file):
            continue
        file_lines, err = _read_scannable_lines(worktree_path, rel_file)
        if err is not None:
            findings.append(
                Finding(
                    severity="error",
                    message=err,
                    file=rel_file,
                    rule="security.unscannable_file",
                )
            )
            continue
        if rel_file not in by_file and file_lines is not None:
            by_file[rel_file] = file_lines

    for rel_file, lines in by_file.items():
        if _is_exempt(rel_file):
            continue
        for line_no, text in lines:
            for rule_id, msg in scan_line_for_secrets(text):
                findings.append(
                    Finding(
                        severity="error",
                        message=msg,
                        file=rel_file,
                        line=line_no,
                        rule=rule_id,
                    )
                )
            for endings, rule_id, pattern, msg in _FILE_RULES:
                if rel_file.endswith(endings) and pattern.search(text):
                    findings.append(
                        Finding(
                            severity="warning",
                            message=msg,
                            file=rel_file,
                            line=line_no,
                            rule=rule_id,
                        )
                    )
            for rule_id, pattern, msg in _RULES:
                if pattern.search(text):
                    # Allow exported="true" if permission is declared on the same line
                    if rule_id == "security.exported_without_permission" and "permission" in text:
                        continue
                    severity = "error" if rule_id in (
                        "security.world_readable_mode",
                        "security.sensitive_logging",
                    ) else "warning"
                    findings.append(
                        Finding(
                            severity=severity,
                            message=msg,
                            file=rel_file,
                            line=line_no,
                            rule=rule_id,
                        )
                    )

    if snapshot is not None and snapshot.base_sha:
        try:
            history = diff_branch_history(worktree_path, snapshot.base_sha)
        except SnapshotError as exc:
            return changes_unavailable("security", exc)
        reported: set[tuple[str, str, str]] = set()
        for commit, diff in history:
            for rel_file, commit_lines in diff.added_lines.items():
                if _is_exempt(rel_file):
                    continue
                for line_no, text in commit_lines:
                    for rule_id, msg in scan_line_for_secrets(text):
                        if (rel_file, text, rule_id) in reported:
                            continue
                        reported.add((rel_file, text, rule_id))
                        findings.append(
                            Finding(
                                severity="error",
                                message=(
                                    f"{msg} (in newly delivered branch history, "
                                    f"commit {commit[:12]})"
                                ),
                                file=rel_file,
                                line=line_no,
                                rule=rule_id,
                            )
                        )

    errors = [f for f in findings if f.severity == "error"]
    if errors:
        return GateResult(
            gate="security",
            passed=False,
            status="failed",
            summary=f"Security scan found {len(errors)} blocking issue(s).",
            findings=findings,
            evidence={
                "files_scanned": len(by_file),
                "error_count": len(errors),
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            },
        )

    return GateResult(
        gate="security",
        passed=True,
        status="passed",
        summary=(
            f"Security scan passed ({len(by_file)} file(s) scanned, {len(findings)} warning(s))."
        ),
        findings=findings,
        evidence={
            "files_scanned": len(by_file),
            "warning_count": len(findings),
            "candidate_hash": snapshot.candidate_hash if snapshot else None,
        },
    )
