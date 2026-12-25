"""Spec acceptance-criteria verification gate with strict typed evidence."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from aea.models import Finding, GateResult

_AC_DEF_PATTERN = re.compile(r"^\s*(?:[-*]|\d+\.)?\s*\*{0,2}(AC-\d+)\b", re.MULTILINE)
_VALID_EVIDENCE_TYPES = {"gradle_test", "command", "device", "static_check"}


def _validate_evidence_item(ac: str, item: Any) -> str | None:
    if not isinstance(item, dict):
        return (
            f"{ac} evidence must be a typed object {{type, ref, passed}}, "
            f"not {type(item).__name__}."
        )
    ev_type = item.get("type")
    ref = item.get("ref")
    passed = item.get("passed")
    if ev_type not in _VALID_EVIDENCE_TYPES:
        return f"{ac} evidence 'type' must be one of {sorted(_VALID_EVIDENCE_TYPES)}."
    if not isinstance(ref, str) or not ref.strip():
        return f"{ac} evidence 'ref' must be a non-empty string."
    if passed is not True:
        return f"{ac} evidence 'passed' must be boolean true."
    return None


def run_spec_gate(
    worktree_path: Path,
    run_dir: Path | None = None,
    artifacts: dict[str, str] | None = None,
    require_spec: bool = False,
) -> GateResult:
    """Verify every AC-* in spec.md is unique and has typed passing evidence in verify.json."""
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

    spec_text = spec_path.read_text(encoding="utf-8")
    raw_criteria = _AC_DEF_PATTERN.findall(spec_text)
    if not raw_criteria:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="spec.md must define at least one numbered AC-<n> criterion.",
            findings=[
                Finding(
                    severity="error",
                    message="No AC-<n> criteria found in spec.md.",
                    rule="spec.empty_criteria",
                )
            ],
            evidence={"criteria": []},
        )

    seen: set[str] = set()
    dups: list[str] = []
    for c in raw_criteria:
        if c in seen:
            dups.append(c)
        seen.add(c)
    if dups:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Duplicate acceptance criteria in spec.md: {sorted(set(dups))}",
            findings=[
                Finding(
                    severity="error",
                    message=f"Duplicate AC ID: {d}",
                    rule="spec.duplicate_ac",
                )
                for d in sorted(set(dups))
            ],
            evidence={"duplicates": sorted(set(dups))},
        )

    criteria = sorted(seen)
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

    try:
        verify_data = json.loads(verify_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Invalid JSON in verify.json: {exc}",
            findings=[Finding(severity="error", message=str(exc), rule="spec.invalid_verify")],
            evidence={"criteria": criteria},
        )

    covered = verify_data.get("criteria_evidence")
    if not isinstance(covered, dict):
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="verify.json must contain a 'criteria_evidence' object.",
            findings=[
                Finding(
                    severity="error",
                    message="Invalid 'criteria_evidence' in verify.json.",
                    rule="spec.invalid_evidence",
                )
            ],
            evidence={"criteria": criteria},
        )

    errors: list[Finding] = []
    for c in criteria:
        if c not in covered:
            errors.append(
                Finding(
                    severity="error",
                    message=f"Acceptance criterion {c} lacks evidence in verify.json",
                    rule="spec.uncovered_criterion",
                )
            )
            continue
        err = _validate_evidence_item(c, covered[c])
        if err:
            errors.append(Finding(severity="error", message=err, rule="spec.invalid_evidence"))

    if errors:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Spec verification failed with {len(errors)} issue(s).",
            findings=errors,
            evidence={"criteria": criteria},
        )

    return GateResult(
        gate="spec",
        passed=True,
        status="passed",
        summary=f"All {len(criteria)} acceptance criteria have valid typed evidence.",
        evidence={"criteria": criteria},
    )
