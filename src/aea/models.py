"""Core data models for Android Engineer Agent runs, stages, and gates."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class TaskSize(StrEnum):
    TRIVIAL = "trivial"
    STANDARD = "standard"
    COMPLEX = "complex"


class Stage(StrEnum):
    UNDERSTAND = "understand"
    EXPLORE = "explore"
    SPEC = "spec"
    DESIGN = "design"
    IMPLEMENT = "implement"
    VERIFY = "verify"
    REVIEW = "review"
    DELIVER = "deliver"


class RunStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    AWAITING_APPROVAL = "awaiting_approval"
    BLOCKED = "blocked"
    COMPLETED = "completed"


class AuthorityDecision(StrEnum):
    ALLOWED = "allowed"
    APPROVAL_REQUIRED = "approval_required"
    FORBIDDEN = "forbidden"


TRIVIAL_FLOW: list[Stage] = [
    Stage.UNDERSTAND,
    Stage.IMPLEMENT,
    Stage.VERIFY,
    Stage.REVIEW,
    Stage.DELIVER,
]

FULL_FLOW: list[Stage] = [
    Stage.UNDERSTAND,
    Stage.EXPLORE,
    Stage.SPEC,
    Stage.DESIGN,
    Stage.IMPLEMENT,
    Stage.VERIFY,
    Stage.REVIEW,
    Stage.DELIVER,
]


def stages_for_size(size: TaskSize) -> list[Stage]:
    """Return the ordered stage sequence for the given task size."""
    if size == TaskSize.TRIVIAL:
        return list(TRIVIAL_FLOW)
    return list(FULL_FLOW)


@dataclass
class Finding:
    severity: str  # "error" | "warning" | "info"
    message: str
    file: str | None = None
    line: int | None = None
    rule: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class GateResult:
    gate: str
    passed: bool
    status: str  # "passed" | "failed" | "skipped" | "approval_required"
    summary: str
    findings: list[Finding] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["findings"] = [f.to_dict() for f in self.findings]
        return data


def changes_unavailable(gate: str, exc: Exception) -> GateResult:
    """Fail-closed result for a gate that could not determine what changed."""
    return GateResult(
        gate=gate,
        passed=False,
        status="unavailable",
        summary=f"Cannot determine the changes to check: {exc}",
        findings=[Finding(severity="error", message=str(exc), rule=f"{gate}.git_error")],
    )


@dataclass
class RunState:
    run_id: str
    task: str
    repo_path: str
    worktree_path: str
    branch: str
    size: TaskSize
    current_stage: Stage
    base_sha: str = ""
    repo_identity: str = ""
    status: RunStatus = RunStatus.IN_PROGRESS
    completed_stages: list[str] = field(default_factory=list)
    approvals: list[str] = field(default_factory=list)
    approval_records: list[dict[str, Any]] = field(default_factory=list)
    pending_approvals: list[str] = field(default_factory=list)
    gate_history: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    artifacts: dict[str, str] = field(default_factory=dict)
    artifact_records: dict[str, dict[str, Any]] = field(default_factory=dict)
    verified_candidate_hash: str = ""
    policy_digest: str = ""
    trust_mode: str = "advisory"
    state_mac: str = ""
    project_subpath: str = ""
    baseline_warnings: list[str] = field(default_factory=list)
    implementer_id: str = ""
    review_verdict: str | None = None
    review_record: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["size"] = self.size.value
        data["current_stage"] = self.current_stage.value
        data["status"] = self.status.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunState:
        return cls(
            run_id=data["run_id"],
            task=data["task"],
            repo_path=data["repo_path"],
            worktree_path=data["worktree_path"],
            branch=data["branch"],
            size=TaskSize(data["size"]),
            current_stage=Stage(data["current_stage"]),
            base_sha=data.get("base_sha", ""),
            repo_identity=data.get("repo_identity", ""),
            status=RunStatus(data.get("status", RunStatus.IN_PROGRESS.value)),
            completed_stages=list(data.get("completed_stages", [])),
            approvals=list(data.get("approvals", [])),
            approval_records=list(data.get("approval_records", [])),
            pending_approvals=list(data.get("pending_approvals", [])),
            gate_history=dict(data.get("gate_history", {})),
            artifacts=dict(data.get("artifacts", {})),
            artifact_records=dict(data.get("artifact_records", {})),
            verified_candidate_hash=data.get("verified_candidate_hash", ""),
            policy_digest=data.get("policy_digest", ""),
            trust_mode=data.get("trust_mode", "advisory"),
            state_mac=data.get("state_mac", ""),
            project_subpath=data.get("project_subpath", ""),
            baseline_warnings=list(data.get("baseline_warnings", [])),
            implementer_id=data.get("implementer_id", ""),
            review_verdict=data.get("review_verdict"),
            review_record=dict(data.get("review_record", {})),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
        )
