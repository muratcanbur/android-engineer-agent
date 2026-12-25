"""Spec acceptance-criteria verification gate."""

from __future__ import annotations

import json
import re
from pathlib import Path

from aea.models import Finding, GateResult

_AC_PATTERN = re.compile(r"\b(AC-\d+)\b")


def run_spec_gate(
    worktree_path: Path,
    run_dir: Path | None = None,
    artifacts: dict[str, str] | None = None,
) -> GateResult:
    """Verify every AC-* in spec.md has mapped evidence in verify.json."""
    artifacts = artifacts or {}
    spec_path: Path | None = None
    if "spec" in artifacts:
        spec_path = Path(artifacts["spec"])
    elif run_dir and (run_dir / "spec.md").exists():
        spec_path = run_dir / "spec.md"

    if spec_path is None or not spec_path.exists():
        return GateResult(
            gate="spec",
            passed=True,
            status="skipped",
            summary="No spec.md artifact present; spec coverage check skipped.",
            evidence={"spec_present": False},
        )

    spec_text = spec_path.read_text(encoding="utf-8")
    criteria = sorted(set(_AC_PATTERN.findall(spec_text)))
    if not criteria:
        return GateResult(
            gate="spec",
            passed=True,
            status="passed",
            summary="Spec present with no numbered AC-* items.",
            evidence={"criteria": []},
        )

    verify_path: Path | None = None
    if "verify" in artifacts:
        verify_path = Path(artifacts["verify"])
    elif run_dir and (run_dir / "verify.json").exists():
        verify_path = run_dir / "verify.json"

    if verify_path is None or not verify_path.exists():
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"verify.json missing; cannot verify {len(criteria)} acceptance criteria.",
            findings=[
                Finding(
                    severity="error",
                    message=f"Missing verify.json for criteria: {', '.join(criteria)}",
                    rule="spec.missing_verify",
                )
            ],
            evidence={"criteria": criteria},
        )

    verify_data = json.loads(verify_path.read_text(encoding="utf-8"))
    covered = verify_data.get("criteria_evidence", {})
    missing = [c for c in criteria if not covered.get(c)]
    if missing:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Missing verification evidence for: {', '.join(missing)}",
            findings=[
                Finding(
                    severity="error",
                    message=f"Acceptance criterion {c} lacks evidence in verify.json",
                    rule="spec.uncovered_criterion",
                )
                for c in missing
            ],
            evidence={"criteria": criteria, "missing": missing},
        )

    return GateResult(
        gate="spec",
        passed=True,
        status="passed",
        summary=f"All {len(criteria)} acceptance criteria have recorded evidence.",
        evidence={"criteria": criteria},
    )
