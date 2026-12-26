"""Static security diff scanner for Android Kotlin/Java/XML changes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from aea.models import Finding, GateResult
from aea.paths import is_internal_aea_path
from aea.snapshot import ChangeSnapshot, _parse_added_lines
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


def _added_lines_by_file(worktree_path: Path) -> tuple[dict[str, list[tuple[int, str]]], list[str]]:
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
        check=False,
    )
    if res.returncode != 0:
        return {}, []
    diff_text = res.stdout.decode("utf-8", errors="replace")
    by_file = _parse_added_lines(diff_text)

    expected: list[str] = []
    status_res = subprocess.run(
        ["git", "diff", "-z", "--name-status", "HEAD"],
        cwd=worktree_path,
        capture_output=True,
        check=False,
    )
    if status_res.returncode == 0:
        tokens = [
            t.decode("utf-8", errors="surrogateescape")
            for t in status_res.stdout.split(b"\x00")
            if t
        ]
        i = 0
        while i < len(tokens):
            st = tokens[i]
            i += 1
            if st.startswith(("R", "C")) and i + 1 < len(tokens):
                new_p = tokens[i + 1]
                i += 2
                if not is_internal_aea_path(new_p):
                    expected.append(new_p)
            elif i < len(tokens):
                p = tokens[i]
                i += 1
                if st != "D" and not is_internal_aea_path(p):
                    expected.append(p)

    untracked_res = subprocess.run(
        ["git", "ls-files", "-z", "--others", "--exclude-standard"],
        cwd=worktree_path,
        capture_output=True,
        check=False,
    )
    if untracked_res.returncode == 0:
        for item in untracked_res.stdout.split(b"\x00"):
            if not item:
                continue
            p = item.decode("utf-8", errors="surrogateescape")
            if not is_internal_aea_path(p) and p not in expected:
                expected.append(p)

    return by_file, sorted(set(expected))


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
    if full.suffix.lower() in _BINARY_ASSET_EXTS:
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
    return [(idx + 1, ln) for idx, ln in enumerate(text.splitlines())], None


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
    elif snapshot is not None:
        by_file = {k: list(v) for k, v in snapshot.added_lines.items()}
        deleted_set = set(snapshot.deleted_files)
        expected_files = [f for f in snapshot.changed_files if f not in deleted_set]
    else:
        by_file, expected_files = _added_lines_by_file(worktree_path)

    for rel_file in expected_files:
        if rel_file.endswith(("Test.kt", "Tests.kt", "Test.java")):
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
        if rel_file.endswith(("Test.kt", "Tests.kt", "Test.java")):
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
        hist_res = subprocess.run(
            [
                "git",
                "-c",
                "diff.noprefix=false",
                "-c",
                "diff.mnemonicPrefix=false",
                "log",
                "-p",
                "--no-color",
                "--no-ext-diff",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                "-U0",
                f"{snapshot.base_sha}..HEAD",
            ],
            cwd=worktree_path,
            capture_output=True,
            check=False,
        )
        if hist_res.returncode == 0 and hist_res.stdout:
            hist_lines = _parse_added_lines(hist_res.stdout.decode("utf-8", errors="replace"))
            for rel_file, lines in hist_lines.items():
                if rel_file.endswith(("Test.kt", "Tests.kt", "Test.java")):
                    continue
                for line_no, text in lines:
                    for rule_id, msg in scan_line_for_secrets(text):
                        findings.append(
                            Finding(
                                severity="error",
                                message=f"{msg} (in newly delivered branch history)",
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
