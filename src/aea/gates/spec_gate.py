"""Spec acceptance-criteria verification gate with strict typed evidence."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aea.models import Finding, GateResult
from aea.snapshot import ChangeSnapshot
from aea.verification.ac_validator import validate_acceptance_evidence


def run_spec_gate(
    worktree_path: Path,
    run_dir: Path | None = None,
    artifacts: dict[str, str] | None = None,
    require_spec: bool = False,
    snapshot: ChangeSnapshot | None = None,
    expected_spec_digest: str | None = None,
    engine_task_evidences: list[dict[str, Any]] | None = None,
    trust_mode: str = "advisory",
    authority_secret: str | None = None,
) -> GateResult:
    """Verify every AC-* in spec.md against bound, engine-generated evidence."""
    artifacts = artifacts or {}
    spec_path: Path | None = None
    if "spec" in artifacts:
        spec_path = Path(artifacts["spec"])
    elif run_dir and (run_dir / "spec.md").exists():
        spec_path = run_dir / "spec.md"

    if spec_path is None or not spec_path.exists():
        if require_spec:
            return GateResult(
                gate="spec",
                passed=False,
                status="failed",
                summary="Required spec.md artifact is missing (fail-closed).",
                findings=[
                    Finding(
                        severity="error",
                        message="Missing required spec.md artifact.",
                        rule="spec.missing_spec",
                    )
                ],
                evidence={"spec_present": False},
            )
        return GateResult(
            gate="spec",
            passed=True,
            status="not_applicable",
            summary="No spec.md artifact present (trivial run).",
            evidence={"spec_present": False},
        )

    verify_path: Path | None = None
    if "verify" in artifacts:
        verify_path = Path(artifacts["verify"])
    elif run_dir is not None:
        verify_path = run_dir / "verify.json"
    else:
        verify_path = worktree_path / "verify.json"

    expected_cand = snapshot.candidate_hash if snapshot and snapshot.candidate_hash else None
    return validate_acceptance_evidence(
        spec_path=spec_path,
        verify_path=verify_path,
        expected_candidate_hash=expected_cand,
        worktree_path=worktree_path,
        strict_candidate=bool(expected_cand),
        expected_spec_digest=expected_spec_digest,
        engine_task_evidences=engine_task_evidences,
        trust_mode=trust_mode,
        authority_secret=authority_secret,
    )
