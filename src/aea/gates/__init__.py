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
        auth_res = run_authority_gate(
            worktree_path,
            approvals=approvals,
            snapshot=snapshot,
            trusted_repo_path=trusted_repo_path,
        )
        sec_res = run_security_gate(worktree_path, snapshot=snapshot)
        conv_res = run_conventions_gate(worktree_path, snapshot=snapshot)
        if not auth_res.passed or not sec_res.passed:
            blocked_gradle = GateResult(
                gate="gradle",
                passed=False,
                status="blocked",
                summary="Blocked before Gradle execution: safety gates failed.",
                evidence={"blocked_by_safety_gate": True},
            )
            return [auth_res, sec_res, conv_res, blocked_gradle]
        gradle_res = run_gradle_gate(
            worktree_path,
            with_device=with_device,
            approvals=approvals,
            snapshot=snapshot,
            trusted_repo_path=trusted_repo_path,
            project_subpath=project_subpath,
        )
        return [
            auth_res,
            sec_res,
            conv_res,
            gradle_res,
            run_spec_gate(
                worktree_path,
                run_dir=run_dir,
                artifacts=artifacts,
                require_spec=require_spec,
                snapshot=snapshot,
                engine_task_evidences=gradle_res.evidence.get("task_evidences"),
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
    auth_res = run_authority_gate(
        worktree_path,
        approvals=approvals or [],
        snapshot=snapshot,
        trusted_repo_path=trusted_repo_path,
    )
    sec_res = run_security_gate(worktree_path, snapshot=snapshot)
    conv_res = run_conventions_gate(worktree_path, snapshot=snapshot)
    if not auth_res.passed or not sec_res.passed:
        blocked_gradle = GateResult(
            gate="gradle",
            passed=False,
            status="blocked",
            summary="Blocked before Gradle execution: safety gates failed.",
            evidence={"blocked_by_safety_gate": True},
        )
        return [auth_res, sec_res, conv_res, blocked_gradle]
    gradle_res = run_gradle_gate(
        worktree_path,
        with_device=with_device,
        approvals=approvals,
        snapshot=snapshot,
        trusted_repo_path=trusted_repo_path,
    )
    return [
        auth_res,
        sec_res,
        conv_res,
        gradle_res,
        run_spec_gate(
            worktree_path,
            run_dir=run_dir,
            artifacts=artifacts or {},
            snapshot=snapshot,
            engine_task_evidences=gradle_res.evidence.get("task_evidences"),
        ),
    ]
