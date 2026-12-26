"""Structured build, JUnit, and Android Lint evidence collection with secret redaction."""

from __future__ import annotations

import hashlib
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.verification.planner import PlannedTask

_SECRET_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]{8,}", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(
            r"""((?:api[_-]?key|secret|password|token|private[_-]?key)\s*[:=]\s*["']?)[^\s"']{6,}""",
            re.IGNORECASE,
        ),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}\b"), "[REDACTED_STRIPE_KEY]"),
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "[REDACTED_JWT]",
    ),
    (
        re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
            r"[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
]


def redact_secrets(text: str) -> str:
    """Redact common credentials, bearer tokens, and API keys from command output."""
    out = text
    for pattern, repl in _SECRET_PATTERNS:
        out = pattern.sub(repl, out)
    return out


def redact_structure(obj: Any) -> Any:
    """Recursively redact secrets in nested dicts/lists before persistence or output."""
    if isinstance(obj, str):
        return redact_secrets(obj)
    if isinstance(obj, list):
        return [redact_structure(v) for v in obj]
    if isinstance(obj, dict):
        return {k: redact_structure(v) for k, v in obj.items()}
    return obj


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class JUnitSummary:
    """Parsed JUnit XML summary distinguishing execution, no-tests, skip, failure, and stale."""

    tests: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    status: str = "missing"  # executed_passed|executed_failed|no_tests|all_skipped|...
    report_files: list[str] = field(default_factory=list)
    stale_files: list[str] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class LintSummary:
    """Parsed Android Lint XML summary."""

    errors: int = 0
    warnings: int = 0
    status: str = "missing"  # passed | failed | missing | malformed | stale
    report_files: list[str] = field(default_factory=list)
    stale_files: list[str] = field(default_factory=list)
    parse_errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class TaskExecutionEvidence:
    """Machine-verifiable evidence record for a single verification task."""

    task: str
    command: list[str]
    exit_code: int | None
    timed_out: bool
    duration_seconds: float
    candidate_hash: str
    tool: str = "gradle"
    tool_version: str | None = None
    status: str = "failed"  # passed | failed | timed_out | unavailable
    output_tail: str = ""
    report_digests: dict[str, str] = field(default_factory=dict)
    junit: JUnitSummary | None = None
    lint: LintSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["junit"] = self.junit.to_dict() if self.junit else None
        data["lint"] = self.lint.to_dict() if self.lint else None
        return data


def parse_junit_reports(
    root: Path,
    report_paths: list[str],
    min_mtime: float | None = None,
) -> JUnitSummary:
    """Parse JUnit XML files under report_paths and classify test execution status."""
    xml_files: list[Path] = []
    for rp in report_paths:
        p = root / rp
        if p.is_file() and p.suffix == ".xml":
            xml_files.append(p)
        elif p.is_dir():
            xml_files.extend(sorted(p.rglob("TEST-*.xml")))

    if not xml_files:
        return JUnitSummary(status="missing")

    total_tests = 0
    total_failures = 0
    total_errors = 0
    total_skipped = 0
    report_rels: list[str] = []
    stale_rels: list[str] = []
    parse_errors: list[str] = []

    for xf in xml_files:
        rel = xf.relative_to(root).as_posix()
        report_rels.append(rel)
        if min_mtime is not None and xf.stat().st_mtime < min_mtime:
            stale_rels.append(rel)
            continue
        try:
            tree = ET.parse(xf)
        except ET.ParseError as exc:
            parse_errors.append(f"{rel}: {exc}")
            continue

        xml_root = tree.getroot()
        suites = (
            [xml_root]
            if xml_root.tag == "testsuite"
            else xml_root.findall("testsuite")
        )
        if not suites:
            parse_errors.append(f"{rel}: no <testsuite> element found")
            continue
        for suite in suites:
            try:
                total_tests += int(suite.attrib.get("tests", "0"))
                total_failures += int(suite.attrib.get("failures", "0"))
                total_errors += int(suite.attrib.get("errors", "0"))
                total_skipped += int(suite.attrib.get("skipped", "0"))
            except ValueError as exc:
                parse_errors.append(f"{rel}: invalid integer attribute ({exc})")

    if stale_rels and len(stale_rels) == len(xml_files):
        return JUnitSummary(
            status="stale",
            report_files=report_rels,
            stale_files=stale_rels,
            parse_errors=parse_errors,
        )
    if parse_errors:
        return JUnitSummary(
            tests=total_tests,
            failures=total_failures,
            errors=total_errors,
            skipped=total_skipped,
            status="malformed",
            report_files=report_rels,
            stale_files=stale_rels,
            parse_errors=parse_errors,
        )
    if total_tests == 0:
        status = "no_tests"
    elif total_failures > 0 or total_errors > 0:
        status = "executed_failed"
    elif total_skipped >= total_tests:
        status = "all_skipped"
    else:
        status = "executed_passed"

    return JUnitSummary(
        tests=total_tests,
        failures=total_failures,
        errors=total_errors,
        skipped=total_skipped,
        status=status,
        report_files=report_rels,
        stale_files=stale_rels,
    )


def parse_lint_reports(
    root: Path,
    report_paths: list[str],
    min_mtime: float | None = None,
) -> LintSummary:
    """Parse Android Lint XML reports and classify lint status."""
    xml_files: list[Path] = []
    for rp in report_paths:
        p = root / rp
        if p.is_file() and p.suffix == ".xml":
            xml_files.append(p)

    if not xml_files:
        return LintSummary(status="missing")

    errors = 0
    warnings = 0
    report_rels: list[str] = []
    stale_rels: list[str] = []
    parse_errors: list[str] = []

    for xf in xml_files:
        rel = xf.relative_to(root).as_posix()
        report_rels.append(rel)
        if min_mtime is not None and xf.stat().st_mtime < min_mtime:
            stale_rels.append(rel)
            continue
        try:
            tree = ET.parse(xf)
        except ET.ParseError as exc:
            parse_errors.append(f"{rel}: {exc}")
            continue
        xml_root = tree.getroot()
        for issue in xml_root.findall(".//issue"):
            sev = (issue.attrib.get("severity") or "").lower()
            if sev in ("error", "fatal"):
                errors += 1
            elif sev == "warning":
                warnings += 1

    if stale_rels and len(stale_rels) == len(xml_files):
        return LintSummary(
            status="stale",
            report_files=report_rels,
            stale_files=stale_rels,
        )
    if parse_errors:
        return LintSummary(
            errors=errors,
            warnings=warnings,
            status="malformed",
            report_files=report_rels,
            stale_files=stale_rels,
            parse_errors=parse_errors,
        )
    return LintSummary(
        errors=errors,
        warnings=warnings,
        status="failed" if errors > 0 else "passed",
        report_files=report_rels,
        stale_files=stale_rels,
    )


def execute_planned_task(
    project_root: Path,
    planned: PlannedTask,
    candidate_hash: str,
    tool_version: str | None = None,
) -> TaskExecutionEvidence:
    """Execute a PlannedTask and collect structured, secret-redacted evidence."""
    root = project_root.resolve()
    start = time.time()
    min_mtime = start - 0.05

    cmd = list(planned.command)
    if cmd and cmd[0] == "./gradlew":
        cmd[0] = str(root / "gradlew")

    try:
        res = subprocess.run(
            cmd,
            cwd=root,
            capture_output=True,
            text=True,
            timeout=planned.timeout_seconds,
            check=False,
        )
        duration = round(time.time() - start, 3)
        raw_tail = "\n".join((res.stdout + "\n" + res.stderr).splitlines()[-40:])
        output_tail = redact_secrets(raw_tail)
        exit_code: int | None = res.returncode
        timed_out = False
        status = "passed" if res.returncode == 0 else "failed"
    except subprocess.TimeoutExpired as exc:
        duration = round(time.time() - start, 3)
        raw_tail = (
            ((exc.stdout or "") + "\n" + (exc.stderr or ""))
            if isinstance(exc.stdout, str)
            else ""
        )
        output_tail = redact_secrets(raw_tail[-2000:])
        exit_code = None
        timed_out = True
        status = "timed_out"
    except OSError as exc:
        duration = round(time.time() - start, 3)
        return TaskExecutionEvidence(
            task=planned.task,
            command=planned.command,
            exit_code=None,
            timed_out=False,
            duration_seconds=duration,
            candidate_hash=candidate_hash,
            tool_version=tool_version,
            status="unavailable",
            output_tail=redact_secrets(str(exc)),
        )

    junit = (
        parse_junit_reports(root, planned.expected_reports, min_mtime=min_mtime)
        if planned.category == "unit_test"
        else None
    )
    lint = (
        parse_lint_reports(root, planned.expected_reports, min_mtime=min_mtime)
        if planned.category == "lint"
        else None
    )

    digests: dict[str, str] = {}
    for rel_list in (
        junit.report_files if junit else [],
        lint.report_files if lint else [],
    ):
        for rel in rel_list:
            p = root / rel
            if p.is_file():
                digests[rel] = _sha256_file(p)

    # Fail closed if unit_test or lint has missing, empty, failed, malformed, or stale reports
    if junit and junit.status != "executed_passed":
        status = "failed"
    if lint and lint.status != "passed":
        status = "failed"

    return TaskExecutionEvidence(
        task=planned.task,
        command=planned.command,
        exit_code=exit_code,
        timed_out=timed_out,
        duration_seconds=duration,
        candidate_hash=candidate_hash,
        tool_version=tool_version,
        status=status,
        output_tail=output_tail,
        report_digests=digests,
        junit=junit,
        lint=lint,
    )
