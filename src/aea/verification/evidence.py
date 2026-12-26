"""Structured build, JUnit, and Android Lint evidence collection with secret redaction."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.gradle_output import (
    FAILED,
    NO_SOURCE,
    PLAIN_OUTPUT_FLAGS,
    REUSED,
    failure_reason,
    outcome_of,
    parse_task_outcomes,
)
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
    status: str = "failed"  # passed | no_tests | failed | timed_out | unavailable
    output_tail: str = ""
    outcome: str | None = None  # what Gradle reported, e.g. EXECUTED or UP-TO-DATE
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


def _has_test_sources(module_dir: Path) -> bool:
    """Return True if src/test holds anything that looks like a test."""
    for path in (module_dir / "src" / "test").rglob("*"):
        if path.suffix in (".kt", ".java", ".groovy") and path.is_file():
            text = path.read_text(encoding="utf-8", errors="replace")
            if re.search(r"@(?:Parameterized)?Test\b", text):
                return True
    return False


@dataclass(frozen=True)
class _GradleRun:
    exit_code: int | None
    timed_out: bool
    started: float
    duration: float
    output: str
    unavailable: bool = False


def _as_text(raw: str | bytes | None) -> str:
    return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw or ""


def _run_gradle(
    root: Path, command: list[str], timeout_seconds: int, env: dict[str, str] | None = None
) -> _GradleRun:
    cmd = [str(root / "gradlew") if command[0] == "./gradlew" else command[0], *command[1:]]
    start = time.time()
    try:
        res = subprocess.run(
            cmd,
            cwd=root,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        code, timed_out, output = res.returncode, False, res.stdout + "\n" + res.stderr
    except subprocess.TimeoutExpired as exc:
        output = _as_text(exc.stdout) + "\n" + _as_text(exc.stderr)
        code, timed_out = None, True
    except OSError as exc:
        duration = round(time.time() - start, 3)
        return _GradleRun(None, False, start, duration, str(exc), unavailable=True)
    return _GradleRun(code, timed_out, start, round(time.time() - start, 3), output)


def _collect_evidence(
    root: Path,
    planned: PlannedTask,
    command: list[str],
    run: _GradleRun,
    outcomes: dict[str, str],
    candidate_hash: str,
    tool_version: str | None,
) -> TaskExecutionEvidence:
    outcome = outcome_of(planned.task, outcomes)
    detail = ""
    if run.unavailable:
        status = "unavailable"
    elif run.timed_out:
        status = "timed_out"
    elif run.exit_code == 0:
        status = "passed"
    elif outcome is None:
        status, detail = "failed", "Gradle did not run this task."
    else:
        # Another task may have failed the build.
        status = "failed" if outcome == FAILED else "passed"

    junit: JUnitSummary | None = None
    lint: LintSummary | None = None
    digests: dict[str, str] = {}
    if not run.unavailable:
        # Reports must come from this run, unless Gradle confirms that they still match the
        # current inputs. `lintDebug` only prints the report that `lintReportDebug` writes.
        writer = planned.task
        if planned.category == "lint":
            module, _, name = planned.task.rpartition(":")
            writer = f"{module}:{name.replace('lint', 'lintReport', 1)}" if module else name
        reused = outcome_of(writer, outcomes) in REUSED
        min_mtime = None if reused else run.started - 0.05
        if planned.category in ("unit_test", "device_test"):
            junit = parse_junit_reports(root, planned.expected_reports, min_mtime=min_mtime)
        elif planned.category == "lint":
            lint = parse_lint_reports(root, planned.expected_reports, min_mtime=min_mtime)
        report = junit or lint
        for rel in report.report_files if report else []:
            if (root / rel).is_file():
                digests[rel] = _sha256_file(root / rel)

    # Fail closed on missing, empty, failed, malformed, or stale reports. The one exception is
    # a module for which Gradle finds no tests and which has none in src/test either.
    if status == "passed" and junit and junit.status != "executed_passed":
        module_dir = root / planned.expected_reports[0].partition("build/")[0]
        no_source = planned.category == "unit_test" and outcome == NO_SOURCE
        if no_source and not _has_test_sources(module_dir):
            status = "no_tests"
            junit = JUnitSummary(status="no_tests")
            digests = {}
        else:
            status, detail = "failed", f"Test report: {junit.status}."
    elif junit and junit.status == "executed_failed":
        status = "failed"
        detail = f"{junit.failures + junit.errors} of {junit.tests} test(s) failed."
    if status == "passed" and lint and lint.status != "passed":
        status, detail = "failed", f"Lint report: {lint.status}, {lint.errors} error(s)."

    tail = "\n".join(run.output.splitlines()[-40:])
    if status == "failed" and run.exit_code:
        tail = f"{tail}\n{failure_reason(run.output, limit=400)}"
    return TaskExecutionEvidence(
        task=planned.task,
        command=command,
        exit_code=run.exit_code,
        timed_out=run.timed_out,
        duration_seconds=run.duration,
        candidate_hash=candidate_hash,
        tool_version=tool_version,
        status=status,
        output_tail=redact_secrets(f"{tail}\n{detail}" if detail else tail),
        outcome=outcome,
        report_digests=digests,
        junit=junit,
        lint=lint,
    )


def execute_planned_task(
    project_root: Path,
    planned: PlannedTask,
    candidate_hash: str,
    tool_version: str | None = None,
) -> TaskExecutionEvidence:
    """Execute a PlannedTask and collect structured, secret-redacted evidence."""
    root = project_root.resolve()
    run = _run_gradle(root, planned.command, planned.timeout_seconds)
    outcomes = parse_task_outcomes(run.output)
    return _collect_evidence(
        root, planned, planned.command, run, outcomes, candidate_hash, tool_version
    )


def execute_planned_tasks(
    project_root: Path,
    planned: list[PlannedTask],
    candidate_hash: str,
    timeout_seconds: int | None = None,
    env: dict[str, str] | None = None,
) -> list[TaskExecutionEvidence]:
    """Execute all tasks in one Gradle call and return their evidence in the same order.

    Optional tasks run in a call of their own, so that a missing one cannot stop the others.
    """
    root = project_root.resolve()
    evidence: dict[int, TaskExecutionEvidence] = {}
    for required in (True, False):
        group = [(i, pt) for i, pt in enumerate(planned) if pt.required is required]
        if not group:
            continue
        names = list(dict.fromkeys(pt.task for _, pt in group))
        command = ["./gradlew", *names, "--continue", *PLAIN_OUTPUT_FLAGS, "--no-daemon"]
        timeouts = [pt.timeout_seconds for _, pt in group]
        limit = timeout_seconds or max(max(timeouts), min(sum(timeouts), 3600))
        run = _run_gradle(root, command, limit, env)
        outcomes = parse_task_outcomes(run.output)
        for i, pt in group:
            evidence[i] = _collect_evidence(
                root, pt, command, run, outcomes, candidate_hash, None
            )
        if run.exit_code and all(evidence[i].status in ("passed", "no_tests") for i, _ in group):
            # Something else failed, for example a check that runs after the tests.
            for i, _ in group:
                evidence[i].status = "failed"
                evidence[i].output_tail += "\nThe build failed outside the planned tasks."
    return [evidence[i] for i in range(len(planned))]
