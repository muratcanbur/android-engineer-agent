"""Strict acceptance-criteria-to-evidence validator with candidate hash and digest checks."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from aea.models import Finding, GateResult

_AC_LINE_RE = re.compile(
    r"^\s*(?:[-*]|\d+\.)?\s*\*{0,2}(AC-\d+)\b(?:\s*\[([a-zA-Z0-9_, -]+)\])?",
    re.MULTILINE,
)
_AUTOMATED_EVIDENCE_TYPES = {"gradle_test", "command", "device", "static_check"}
_VALID_EVIDENCE_TYPES = _AUTOMATED_EVIDENCE_TYPES | {"manual_exception"}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _validate_item(
    ac: str,
    item: Any,
    requires_device: bool,
    expected_candidate_hash: str | None,
    worktree_path: Path | None,
) -> str | None:
    if not isinstance(item, dict):
        return f"{ac} evidence must be a JSON object, not {type(item).__name__}."

    ev_type = item.get("type")
    if ev_type not in _VALID_EVIDENCE_TYPES:
        return f"{ac} evidence 'type' must be one of {sorted(_VALID_EVIDENCE_TYPES)}."

    if item.get("passed") is not True:
        return f"{ac} evidence 'passed' must be boolean true."

    item_hash = item.get("candidate_hash")
    if expected_candidate_hash and item_hash and item_hash != expected_candidate_hash:
        return (
            f"{ac} evidence candidate_hash '{item_hash}' does not match "
            f"active candidate '{expected_candidate_hash}'."
        )

    if ev_type == "manual_exception":
        for req_field in ("provenance", "scope", "approved_by", "reason"):
            val = item.get(req_field)
            if not isinstance(val, str) or not val.strip():
                return f"{ac} manual_exception requires non-empty '{req_field}'."
        return None

    ref = item.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        return f"{ac} evidence 'ref' must be a non-empty string."

    if requires_device and ev_type != "device":
        return f"{ac} requires device/instrumented evidence ('type': 'device'), got '{ev_type}'."

    report_path = item.get("report_path")
    report_sha = item.get("report_sha256")
    if report_path and worktree_path is not None:
        rfile = (worktree_path / report_path).resolve()
        if not rfile.is_relative_to(worktree_path.resolve()) or not rfile.is_file():
            return f"{ac} referenced report_path '{report_path}' does not exist."
        if report_sha and _sha256_file(rfile) != report_sha:
            return f"{ac} report_sha256 mismatch for '{report_path}'."

    return None


def validate_acceptance_evidence(
    spec_path: Path,
    verify_path: Path,
    expected_candidate_hash: str | None = None,
    worktree_path: Path | None = None,
    strict_candidate: bool = False,
) -> GateResult:
    """Validate every AC-* in spec.md against actual, candidate-bound evidence in verify.json."""
    if not spec_path.exists():
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="Required spec.md artifact is missing.",
            findings=[
                Finding(severity="error", message="Missing spec.md", rule="spec.missing_spec")
            ],
        )

    spec_text = spec_path.read_text(encoding="utf-8")
    matches = _AC_LINE_RE.findall(spec_text)
    if not matches:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="spec.md must define at least one AC-<n> criterion.",
            findings=[
                Finding(
                    severity="error",
                    message="No AC-<n> criteria found in spec.md.",
                    rule="spec.empty_criteria",
                )
            ],
        )

    ac_tags: dict[str, set[str]] = {}
    dups: list[str] = []
    for ac_id, raw_tags in matches:
        if ac_id in ac_tags:
            dups.append(ac_id)
        tags = {t.strip().lower() for t in raw_tags.split(",") if t.strip()} if raw_tags else set()
        ac_tags[ac_id] = tags

    if dups:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Duplicate acceptance criteria in spec.md: {sorted(set(dups))}",
            findings=[
                Finding(severity="error", message=f"Duplicate AC: {d}", rule="spec.duplicate_ac")
                for d in sorted(set(dups))
            ],
        )

    if not verify_path.exists():
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="verify.json is missing.",
            findings=[
                Finding(severity="error", message="Missing verify.json", rule="spec.missing_verify")
            ],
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
        )

    top_hash = verify_data.get("candidate_hash")
    if expected_candidate_hash:
        if strict_candidate and not top_hash:
            return GateResult(
                gate="spec",
                passed=False,
                status="failed",
                summary="verify.json missing candidate_hash.",
                findings=[
                    Finding(
                        severity="error",
                        message="verify.json must bind to candidate_hash.",
                        rule="spec.missing_candidate_hash",
                    )
                ],
            )
        if top_hash and top_hash != expected_candidate_hash:
            return GateResult(
                gate="spec",
                passed=False,
                status="failed",
                summary=(
                    f"verify.json candidate_hash '{top_hash}' != '{expected_candidate_hash}'."
                ),
                findings=[
                    Finding(
                        severity="error",
                        message="Candidate hash mismatch in verify.json.",
                        rule="spec.candidate_hash_mismatch",
                    )
                ],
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
        )

    findings: list[Finding] = []
    manual_exceptions: list[str] = []
    for ac_id in sorted(ac_tags):
        if ac_id not in covered:
            findings.append(
                Finding(
                    severity="error",
                    message=f"Acceptance criterion {ac_id} lacks evidence in verify.json.",
                    rule="spec.uncovered_criterion",
                )
            )
            continue
        item = covered[ac_id]
        requires_device = bool(ac_tags[ac_id] & {"device", "instrumented"})
        err = _validate_item(
            ac=ac_id,
            item=item,
            requires_device=requires_device,
            expected_candidate_hash=expected_candidate_hash,
            worktree_path=worktree_path,
        )
        if err:
            findings.append(Finding(severity="error", message=err, rule="spec.invalid_evidence"))
        elif isinstance(item, dict) and item.get("type") == "manual_exception":
            manual_exceptions.append(ac_id)

    if findings:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary=f"Spec verification failed with {len(findings)} issue(s).",
            findings=findings,
            evidence={"criteria": sorted(ac_tags), "manual_exceptions": manual_exceptions},
        )

    return GateResult(
        gate="spec",
        passed=True,
        status="passed",
        summary=f"All {len(ac_tags)} acceptance criteria validated with bound evidence.",
        evidence={
            "criteria": sorted(ac_tags),
            "candidate_hash": top_hash or expected_candidate_hash,
            "manual_exceptions": manual_exceptions,
        },
    )
