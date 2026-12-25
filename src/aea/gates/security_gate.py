"""Static security diff scanner for Android Kotlin/Java/XML changes."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from aea.models import Finding, GateResult
from aea.snapshot import ChangeSnapshot

_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "security.hardcoded_secret",
        re.compile(
            r"""(?:api[_-]?key|secret|password|token|bearer)\s*=\s*["'][A-Za-z0-9_\-\.]{12,}["']""",
            re.IGNORECASE,
        ),
        "Potential hardcoded secret or credential in added code.",
    ),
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


def _added_lines_by_file(worktree_path: Path) -> dict[str, list[tuple[int, str]]]:
    res = subprocess.run(
        ["git", "diff", "-U0", "HEAD"],
        cwd=worktree_path,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return {}

    result: dict[str, list[tuple[int, str]]] = {}
    current_file: str | None = None
    line_no = 0
    for raw in res.stdout.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
            result.setdefault(current_file, [])
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            line_no = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++") and current_file:
            result[current_file].append((line_no, raw[1:]))
            line_no += 1
    return result


def run_security_gate(
    worktree_path: Path,
    added_lines: dict[str, list[tuple[int, str]]] | None = None,
    snapshot: ChangeSnapshot | None = None,
) -> GateResult:
    """Scan added lines in git diff or canonical snapshot for security anti-patterns."""
    if added_lines is not None:
        by_file = added_lines
    elif snapshot is not None:
        by_file = {k: list(v) for k, v in snapshot.added_lines.items()}
    else:
        by_file = _added_lines_by_file(worktree_path)
    findings: list[Finding] = []

    for rel_file, lines in by_file.items():
        if rel_file.endswith(("Test.kt", "Tests.kt", "Test.java")):
            continue
        for line_no, text in lines:
            for rule_id, pattern, msg in _RULES:
                if pattern.search(text):
                    # Allow exported="true" if permission is declared on the same line
                    if rule_id == "security.exported_without_permission" and "permission" in text:
                        continue
                    severity = "error" if rule_id in (
                        "security.hardcoded_secret",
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
