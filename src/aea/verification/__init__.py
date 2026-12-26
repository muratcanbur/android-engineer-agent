"""Dynamic Android verification planning, structured evidence, scanners, and AC validation."""

from aea.verification.ac_validator import validate_acceptance_evidence
from aea.verification.device import (
    DeviceTarget,
    InstrumentedVerificationResult,
    discover_devices,
    run_instrumented_verification,
    select_device,
)
from aea.verification.evidence import (
    JUnitSummary,
    LintSummary,
    TaskExecutionEvidence,
    execute_planned_task,
    parse_junit_reports,
    parse_lint_reports,
    redact_secrets,
)
from aea.verification.planner import PlannedTask, VerificationPlan, build_verification_plan
from aea.verification.scanners import ScannerFinding, ScannerReport, run_project_scanners

__all__ = [
    "DeviceTarget",
    "InstrumentedVerificationResult",
    "JUnitSummary",
    "LintSummary",
    "PlannedTask",
    "ScannerFinding",
    "ScannerReport",
    "TaskExecutionEvidence",
    "VerificationPlan",
    "build_verification_plan",
    "discover_devices",
    "execute_planned_task",
    "parse_junit_reports",
    "parse_lint_reports",
    "redact_secrets",
    "run_instrumented_verification",
    "run_project_scanners",
    "select_device",
    "validate_acceptance_evidence",
]
