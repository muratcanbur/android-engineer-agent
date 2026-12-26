"""Automated verification gates for Android Engineer Agent."""

from __future__ import annotations

from pathlib import Path

from aea.gates.authority_gate import run_authority_gate
from aea.gates.conventions_gate import run_conventions_gate
from aea.gates.gradle_gate import run_gradle_gate
from aea.gates.security_gate import run_security_gate
from aea.gates.spec_gate import run_spec_gate
from aea.models import GateResult, Stage
from aea.snapshot import ChangeSnapshot


def _stopped_by_safety_gate(results: list[GateResult]) -> bool:
    return any(not r.passed for r in results if r.gate in ("authority", "security"))


def run_check_gates(
    worktree_path: Path,
    approvals: list[str] | None = None,
    with_device: bool = False,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
    project_subpath: str = "",
) -> list[GateResult]:
    """Run authority, security, conventions and, if the first two pass, Gradle."""
    results = [
        run_authority_gate(
            worktree_path,
            approvals=approvals,
            snapshot=snapshot,
            trusted_repo_path=trusted_repo_path,
        ),
        run_security_gate(worktree_path, snapshot=snapshot),
        run_conventions_gate(worktree_path, snapshot=snapshot, approvals=approvals),
    ]
    if _stopped_by_safety_gate(results):
        blocked = GateResult(
            gate="gradle",
            passed=False,
            status="blocked",
            summary="Blocked before Gradle execution: safety gates failed.",
            evidence={"blocked_by_safety_gate": True},
        )
        return [*results, blocked]
    gradle = run_gradle_gate(
        worktree_path,
        with_device=with_device,
        approvals=approvals,
        snapshot=snapshot,
        trusted_repo_path=trusted_repo_path,
        project_subpath=project_subpath,
    )
    return [*results, gradle]


def run_gates_for_stage(
    stage: Stage,
    worktree_path: Path,
    run_dir: Path,
    approvals: list[str] | None = None,
    artifacts: dict[str, str] | None = None,
    with_device: bool = False,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
    require_spec: bool = False,
    project_subpath: str = "",
) -> list[GateResult]:
    """Run the gates required for a given workflow stage."""
    approvals = approvals or []
    artifacts = artifacts or {}

    if stage in (Stage.UNDERSTAND, Stage.EXPLORE, Stage.SPEC, Stage.DESIGN):
        return [
            GateResult(
                gate="stage_artifact",
                passed=True,
                status="passed",
                summary=f"Stage '{stage.value}' recorded.",
            )
        ]

    if stage == Stage.IMPLEMENT:
        return [
            run_authority_gate(
                worktree_path,
                approvals=approvals,
                snapshot=snapshot,
                trusted_repo_path=trusted_repo_path,
            ),
            run_security_gate(worktree_path, snapshot=snapshot),
            run_conventions_gate(worktree_path, snapshot=snapshot, approvals=approvals),
        ]

    if stage == Stage.VERIFY:
        results = run_check_gates(
            worktree_path,
            approvals=approvals,
            with_device=with_device,
            snapshot=snapshot,
            trusted_repo_path=trusted_repo_path,
            project_subpath=project_subpath,
        )
        if _stopped_by_safety_gate(results):
            return results
        return [
            *results,
            run_spec_gate(
                worktree_path,
                run_dir=run_dir,
                artifacts=artifacts,
                require_spec=require_spec,
                snapshot=snapshot,
                engine_task_evidences=results[-1].evidence.get("task_evidences"),
            ),
        ]

    if stage == Stage.REVIEW:
        return [
            run_authority_gate(
                worktree_path,
                approvals=approvals,
                snapshot=snapshot,
                trusted_repo_path=trusted_repo_path,
            ),
        ]

    return []


def run_all_gates(
    worktree_path: Path,
    run_dir: Path | None = None,
    approvals: list[str] | None = None,
    artifacts: dict[str, str] | None = None,
    with_device: bool = False,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
) -> list[GateResult]:
    """Run the full verification gate suite, stopping before Gradle if safety gates fail."""
    results = run_check_gates(
        worktree_path,
        approvals=approvals,
        with_device=with_device,
        snapshot=snapshot,
        trusted_repo_path=trusted_repo_path,
    )
    if _stopped_by_safety_gate(results):
        return results
    return [
        *results,
        run_spec_gate(
            worktree_path,
            run_dir=run_dir,
            artifacts=artifacts or {},
            snapshot=snapshot,
            engine_task_evidences=results[-1].evidence.get("task_evidences"),
        ),
    ]
