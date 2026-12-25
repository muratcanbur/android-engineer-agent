"""Automated verification gates for Android Engineer Agent."""

from __future__ import annotations

from pathlib import Path

from aea.gates.authority_gate import run_authority_gate
from aea.gates.conventions_gate import run_conventions_gate
from aea.gates.gradle_gate import run_gradle_gate
from aea.gates.security_gate import run_security_gate
from aea.gates.spec_gate import run_spec_gate
from aea.models import GateResult, Stage


def run_gates_for_stage(
    stage: Stage,
    worktree_path: Path,
    run_dir: Path,
    approvals: list[str] | None = None,
    artifacts: dict[str, str] | None = None,
    with_device: bool = False,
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
            run_authority_gate(worktree_path, approvals=approvals),
            run_security_gate(worktree_path),
            run_conventions_gate(worktree_path),
        ]

    if stage == Stage.VERIFY:
        return [
            run_authority_gate(worktree_path, approvals=approvals),
            run_security_gate(worktree_path),
            run_conventions_gate(worktree_path),
            run_gradle_gate(worktree_path, with_device=with_device),
            run_spec_gate(worktree_path, run_dir=run_dir, artifacts=artifacts),
        ]

    if stage == Stage.REVIEW:
        return [
            run_authority_gate(worktree_path, approvals=approvals),
        ]

    return []


def run_all_gates(
    worktree_path: Path,
    run_dir: Path | None = None,
    approvals: list[str] | None = None,
    artifacts: dict[str, str] | None = None,
    with_device: bool = False,
) -> list[GateResult]:
    """Run the full verification gate suite."""
    return [
        run_authority_gate(worktree_path, approvals=approvals or []),
        run_security_gate(worktree_path),
        run_conventions_gate(worktree_path),
        run_gradle_gate(worktree_path, with_device=with_device),
        run_spec_gate(worktree_path, run_dir=run_dir, artifacts=artifacts or {}),
    ]
