"""Project-aware security, manifest, dependency, lint, and convention scanners."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.intelligence.conventions import LayeredConventionsReport, discover_layered_conventions
from aea.snapshot import ChangeSnapshot

_PLACEHOLDER_RE = re.compile(
    r"^(?:changeme|placeholder|example|dummy|sample|replace[_-]?me|your[_-]?.*|"
    r"todo|tbd|none|null|redacted|[*xX0]+)$",
    re.IGNORECASE,
)

SECRET_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "secrets.private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
        "Private key material detected.",
    ),
    (
        "secrets.aws_access_key",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "Potential AWS Access Key ID detected.",
    ),
    (
        "secrets.github_token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{20,}\b"),
        "Potential GitHub personal/app token detected.",
    ),
    (
        "secrets.google_api_key",
        re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
        "Potential Google API key detected.",
    ),
    (
        "secrets.stripe_key",
        re.compile(r"\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,}\b"),
        "Potential Stripe API key detected.",
    ),
    (
        "secrets.slack_token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"),
        "Potential Slack token detected.",
    ),
    (
        "secrets.bearer_jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
        "Potential JWT/Bearer token detected.",
    ),
    (
        "secrets.buildconfig_key",
        re.compile(
            r"""buildConfigField\s*\(?\s*["']String["']\s*,\s*["'][A-Z0-9_]*"""
            r"""(?:KEY|SECRET|TOKEN|PASSWORD|AUTH)[A-Z0-9_]*["']\s*,\s*["']\\?"?"""
            r"""([^"'\n]+?)\\?"?["']""",
            re.IGNORECASE,
        ),
        "Potential hardcoded BuildConfig secret or API key.",
    ),
    (
        "secrets.hardcoded_credential",
        re.compile(
            r"""(?:api[_-]?key|secret(?:_?key)?|password|passwd|pwd|token|bearer|"""
            r"""auth[_-]?token|client[_-]?secret|private[_-]?key)"""
            r"""\s*(?::\s*[A-Za-z0-9_<>\.?]+)?\s*=\s*["']([^"'\n]{8,})["']""",
            re.IGNORECASE,
        ),
        "Potential hardcoded secret or credential.",
    ),
]


def _is_benign_placeholder(value: str) -> bool:
    v = value.strip()
    if not v or len(v) < 8:
        return True
    if v.startswith(("${", "$")) or (v.startswith("<") and v.endswith(">")):
        return True
    return bool(_PLACEHOLDER_RE.match(v))


def scan_line_for_secrets(line: str) -> list[tuple[str, str]]:
    """Return list of (rule_id, message) for secrets detected in line without logging values."""
    hits: list[tuple[str, str]] = []
    for rule_id, pat, msg in SECRET_RULES:
        m = pat.search(line)
        if not m:
            continue
        if m.lastindex and m.lastindex >= 1 and _is_benign_placeholder(m.group(1)):
            continue
        hits.append((rule_id, msg))
    return hits

_WEAKENING_RULES: list[tuple[str, re.Pattern[str], str]] = [
    (
        "conventions.no_ignored_tests",
        re.compile(r"@Ignore\b"),
        "Do not disable tests with @Ignore.",
    ),
    (
        "conventions.no_lint_suppression",
        re.compile(r"@Suppress(?:Lint)?\s*\("),
        "Avoid adding @Suppress/@SuppressLint without justification.",
    ),
]


@dataclass(frozen=True)
class ScannerFinding:
    """Structured finding from a project-aware security or convention scanner."""

    severity: str  # "error" | "warning" | "info"
    location: str
    rule: str
    tool: str
    tool_version: str | None
    message: str
    justified_exception: bool = False
    exception_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScannerReport:
    """Aggregated scanner report for a candidate with coverage gaps."""

    candidate_hash: str
    tools_run: list[dict[str, str | None]] = field(default_factory=list)
    blocking_findings: list[ScannerFinding] = field(default_factory=list)
    exempted_findings: list[ScannerFinding] = field(default_factory=list)
    warnings: list[ScannerFinding] = field(default_factory=list)
    coverage_gaps: list[str] = field(default_factory=list)
    passed: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_hash": self.candidate_hash,
            "tools_run": self.tools_run,
            "blocking_findings": [f.to_dict() for f in self.blocking_findings],
            "exempted_findings": [f.to_dict() for f in self.exempted_findings],
            "warnings": [f.to_dict() for f in self.warnings],
            "coverage_gaps": self.coverage_gaps,
            "passed": self.passed,
        }


def _record_finding(
    finding: ScannerFinding,
    exceptions: dict[str, str],
    blocking: list[ScannerFinding],
    exempted: list[ScannerFinding],
    warnings: list[ScannerFinding],
) -> None:
    file_only = finding.location.split(":")[0]
    reason = exceptions.get(f"{finding.rule}:{file_only}") or exceptions.get(finding.rule)
    if reason and not finding.rule.startswith("conventions.baseline_tamper"):
        exempted.append(
            ScannerFinding(
                severity=finding.severity,
                location=finding.location,
                rule=finding.rule,
                tool=finding.tool,
                tool_version=finding.tool_version,
                message=finding.message,
                justified_exception=True,
                exception_reason=reason,
            )
        )
        return
    if finding.severity == "error":
        blocking.append(finding)
    else:
        warnings.append(finding)


def run_project_scanners(
    project_root: Path,
    snapshot: ChangeSnapshot | None = None,
    conventions: LayeredConventionsReport | None = None,
    lint_report_paths: list[str] | None = None,
    detekt_report_paths: list[str] | None = None,
    exceptions: dict[str, str] | None = None,
) -> ScannerReport:
    """Scan complete candidate for secrets, manifest/dependency risks, lint, and conventions."""
    root = project_root.resolve()
    if conventions is None:
        conventions = discover_layered_conventions(root)
    exc_map = dict(exceptions or {})

    tools_run: list[dict[str, str | None]] = [
        {"tool": "aea-secrets-scanner", "version": "0.1.0"},
        {"tool": "aea-manifest-dependency-scanner", "version": "0.1.0"},
        {"tool": "aea-conventions-scanner", "version": "0.1.0"},
    ]
    blocking: list[ScannerFinding] = []
    exempted: list[ScannerFinding] = []
    warnings: list[ScannerFinding] = []
    coverage_gaps: list[str] = []

    candidate_hash = snapshot.candidate_hash if snapshot else ""
    files_to_scan: list[str] = []
    if snapshot:
        files_to_scan = sorted(
            (set(snapshot.changed_files) | set(snapshot.untracked_files))
            - set(snapshot.deleted_files)
        )
    else:
        files_to_scan = sorted(
            p.relative_to(root).as_posix()
            for p in root.rglob("*")
            if p.is_file() and ".git" not in p.parts and "build" not in p.parts
        )

    for rel in files_to_scan:
        fpath = root / rel
        if not fpath.is_file():
            continue

        # Baseline tampering check
        if fpath.name in ("lint-baseline.xml", "detekt-baseline.xml"):
            _record_finding(
                ScannerFinding(
                    severity="error",
                    location=rel,
                    rule="conventions.baseline_tamper",
                    tool="aea-conventions-scanner",
                    tool_version="0.1.0",
                    message=f"Modifying baseline file {fpath.name} weakens static checks.",
                ),
                exc_map,
                blocking,
                exempted,
                warnings,
            )
            continue

        try:
            lines = fpath.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        is_test = rel.endswith(("Test.kt", "Tests.kt", "Test.java", "Spec.kt"))

        for idx, line in enumerate(lines, start=1):
            loc = f"{rel}:{idx}"
            if not is_test:
                for rule_id, msg in scan_line_for_secrets(line):
                    _record_finding(
                        ScannerFinding(
                            severity="error",
                            location=loc,
                            rule=rule_id,
                            tool="aea-secrets-scanner",
                            tool_version="0.1.0",
                            message=msg,
                        ),
                        exc_map,
                        blocking,
                        exempted,
                        warnings,
                    )

            if fpath.name == "AndroidManifest.xml":
                if 'android:usesCleartextTraffic="true"' in line:
                    _record_finding(
                        ScannerFinding(
                            severity="error",
                            location=loc,
                            rule="manifest.cleartext_traffic",
                            tool="aea-manifest-dependency-scanner",
                            tool_version="0.1.0",
                            message="Manifest enables cleartext HTTP traffic.",
                        ),
                        exc_map,
                        blocking,
                        exempted,
                        warnings,
                    )
                if 'android:exported="true"' in line and "android:permission" not in line:
                    _record_finding(
                        ScannerFinding(
                            severity="warning",
                            location=loc,
                            rule="manifest.exported_without_permission",
                            tool="aea-manifest-dependency-scanner",
                            tool_version="0.1.0",
                            message="Exported component lacks explicit android:permission.",
                        ),
                        exc_map,
                        blocking,
                        exempted,
                        warnings,
                    )

            if (
                fpath.name
                in ("build.gradle", "build.gradle.kts", "settings.gradle", "settings.gradle.kts")
                and "http://" in line
                and "localhost" not in line
                and "127.0.0.1" not in line
            ):
                _record_finding(
                        ScannerFinding(
                            severity="error",
                            location=loc,
                            rule="dependency.insecure_http_repo",
                            tool="aea-manifest-dependency-scanner",
                            tool_version="0.1.0",
                            message="Insecure http:// repository or dependency URL in Gradle file.",
                        ),
                        exc_map,
                        blocking,
                        exempted,
                        warnings,
                    )

    # Check diff for newly added check-weakening annotations
    if snapshot:
        for rel, added in snapshot.added_lines.items():
            for line_no, text in added:
                for rule_id, pat, msg in _WEAKENING_RULES:
                    if pat.search(text):
                        _record_finding(
                            ScannerFinding(
                                severity="error",
                                location=f"{rel}:{line_no}",
                                rule=rule_id,
                                tool="aea-conventions-scanner",
                                tool_version="0.1.0",
                                message=msg,
                            ),
                            exc_map,
                            blocking,
                            exempted,
                            warnings,
                        )

    # Ingest Android Lint XML reports if provided
    if lint_report_paths:
        tools_run.append({"tool": "android-lint", "version": "agp"})
        for rp in lint_report_paths:
            p = root / rp
            if not p.is_file():
                coverage_gaps.append(f"Expected Android Lint report missing: {rp}")
                continue
            try:
                tree = ET.parse(p)
                for issue in tree.getroot().findall(".//issue"):
                    sev = (issue.attrib.get("severity") or "warning").lower()
                    loc_el = issue.find("location")
                    loc_file = loc_el.attrib.get("file", rp) if loc_el is not None else rp
                    loc_line = loc_el.attrib.get("line") if loc_el is not None else None
                    loc = f"{loc_file}:{loc_line}" if loc_line else loc_file
                    _record_finding(
                        ScannerFinding(
                            severity="error" if sev in ("error", "fatal") else "warning",
                            location=loc,
                            rule=f"lint.{issue.attrib.get('id', 'unknown')}",
                            tool="android-lint",
                            tool_version="agp",
                            message=issue.attrib.get("message", "Android Lint issue"),
                        ),
                        exc_map,
                        blocking,
                        exempted,
                        warnings,
                    )
            except ET.ParseError as exc:
                coverage_gaps.append(f"Malformed Android Lint report {rp}: {exc}")

    # Ingest Detekt XML if detekt.yml is configured
    has_detekt = any(e.path.endswith("detekt.yml") for e in conventions.entries)
    if has_detekt:
        if not detekt_report_paths:
            coverage_gaps.append(
                "detekt.yml is configured in repository but no detekt report was provided."
            )
        else:
            tools_run.append({"tool": "detekt", "version": "configured"})
            for rp in detekt_report_paths:
                p = root / rp
                if not p.is_file():
                    coverage_gaps.append(f"Expected Detekt report missing: {rp}")
                    continue
                try:
                    tree = ET.parse(p)
                    for file_el in tree.getroot().findall(".//file"):
                        fname = file_el.attrib.get("name", rp)
                        for err_el in file_el.findall("error"):
                            line = err_el.attrib.get("line")
                            loc = f"{fname}:{line}" if line else fname
                            _record_finding(
                                ScannerFinding(
                                    severity="error",
                                    location=loc,
                                    rule=f"detekt.{err_el.attrib.get('source', 'rule')}",
                                    tool="detekt",
                                    tool_version="configured",
                                    message=err_el.attrib.get("message", "Detekt violation"),
                                ),
                                exc_map,
                                blocking,
                                exempted,
                                warnings,
                            )
                except ET.ParseError as exc:
                    coverage_gaps.append(f"Malformed Detekt report {rp}: {exc}")

    return ScannerReport(
        candidate_hash=candidate_hash,
        tools_run=tools_run,
        blocking_findings=blocking,
        exempted_findings=exempted,
        warnings=warnings,
        coverage_gaps=coverage_gaps,
        passed=(len(blocking) == 0),
    )
