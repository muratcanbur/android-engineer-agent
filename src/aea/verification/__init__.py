"""Dynamic Android verification planning, structured evidence, and AC validation."""

from aea.verification.ac_validator import validate_acceptance_evidence
from aea.verification.device import DeviceTarget, discover_devices, select_device
from aea.verification.evidence import (
    JUnitSummary,
    LintSummary,
    TaskExecutionEvidence,
    execute_planned_task,
    execute_planned_tasks,
    parse_junit_reports,
    parse_lint_reports,
    redact_secrets,
)
from aea.verification.planner import PlannedTask, VerificationPlan, build_verification_plan

__all__ = [
    "DeviceTarget",
    "JUnitSummary",
    "LintSummary",
    "PlannedTask",
    "TaskExecutionEvidence",
    "VerificationPlan",
    "build_verification_plan",
    "discover_devices",
    "execute_planned_task",
    "execute_planned_tasks",
    "parse_junit_reports",
    "parse_lint_reports",
    "redact_secrets",
    "select_device",
    "validate_acceptance_evidence",
]
