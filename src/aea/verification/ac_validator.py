"""Strict acceptance-criteria-to-evidence validator with candidate hash and digest checks."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import xml.etree.ElementTree as ET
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


def sign_manual_exception_attestation(
    secret: str,
    ac: str,
    spec_digest: str,
    candidate_hash: str,
    approved_by: str,
    scope: str,
    reason: str,
) -> str:
    """Compute an HMAC-SHA256 attestation for an authorized manual_exception."""
    payload = json.dumps(
        {
            "kind": "manual_exception",
            "ac": ac,
            "spec_digest": spec_digest,
            "candidate_hash": candidate_hash,
            "approved_by": approved_by.strip(),
            "scope": scope.strip(),
            "reason": reason.strip(),
        },
        sort_keys=True,
    )
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _collect_engine_test_refs(
    worktree_path: Path | None,
    engine_task_evidences: list[dict[str, Any]] | None,
) -> tuple[set[str], set[str], dict[str, str]]:
    """Return (passed_tasks, passed_test_ids, report_digests) from engine-generated evidence."""
    passed_tasks: set[str] = set()
    passed_test_ids: set[str] = set()
    report_digests: dict[str, str] = {}
    if not engine_task_evidences:
        return passed_tasks, passed_test_ids, report_digests

    for ev in engine_task_evidences:
        if ev.get("status") != "passed":
            continue
        task_name = ev.get("task")
        if isinstance(task_name, str) and task_name:
            passed_tasks.add(task_name)
        digests = ev.get("report_digests")
        if isinstance(digests, dict):
            for k, v in digests.items():
                if isinstance(k, str) and isinstance(v, str):
                    report_digests[k] = v

        junit = ev.get("junit")
        if worktree_path is not None and isinstance(junit, dict):
            for rel in junit.get("report_files", []):
                rfile = (worktree_path / rel).resolve()
                if not rfile.is_relative_to(worktree_path.resolve()) or not rfile.is_file():
                    continue
                try:
                    tree = ET.parse(rfile)
                except ET.ParseError:
                    continue
                xroot = tree.getroot()
                suites = [xroot] if xroot.tag == "testsuite" else xroot.findall("testsuite")
                for suite in suites:
                    sname = suite.attrib.get("name", "")
                    if sname:
                        passed_test_ids.add(sname)
                    for tc in suite.findall("testcase"):
                        if tc.find("failure") is not None or tc.find("error") is not None:
                            continue
                        if tc.find("skipped") is not None:
                            continue
                        cname = tc.attrib.get("classname", "")
                        tname = tc.attrib.get("name", "")
                        if cname and tname:
                            passed_test_ids.add(f"{cname}#{tname}")
                            passed_test_ids.add(f"{cname}.{tname}")
                            passed_test_ids.add(cname)
                        if tname:
                            passed_test_ids.add(tname)

    return passed_tasks, passed_test_ids, report_digests


def _validate_item(
    ac: str,
    item: Any,
    requires_device: bool,
    expected_candidate_hash: str | None,
    worktree_path: Path | None,
    *,
    actual_spec_digest: str = "",
    passed_tasks: set[str] | None = None,
    passed_test_ids: set[str] | None = None,
    engine_report_digests: dict[str, str] | None = None,
    has_engine_evidence: bool = False,
    trust_mode: str = "advisory",
    authority_secret: str | None = None,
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
        approved_by = str(item["approved_by"]).strip()
        if approved_by in ("aea-implementer", "agent", "self"):
            return f"{ac} manual_exception cannot be approved by agent identity '{approved_by}'."
        if trust_mode == "enforced" or authority_secret:
            if not authority_secret:
                return f"{ac} manual_exception requires an external authority key in enforced mode."
            att = str(item.get("attestation", "")).strip()
            expected_att = sign_manual_exception_attestation(
                secret=authority_secret,
                ac=ac,
                spec_digest=actual_spec_digest,
                candidate_hash=expected_candidate_hash or "",
                approved_by=approved_by,
                scope=str(item["scope"]),
                reason=str(item["reason"]),
            )
            if not att or not hmac.compare_digest(att, expected_att):
                return f"{ac} manual_exception lacks valid external authority attestation."
        return None

    ref = item.get("ref")
    if not isinstance(ref, str) or not ref.strip():
        return f"{ac} evidence 'ref' must be a non-empty string."

    if requires_device and ev_type != "device":
        return f"{ac} requires device/instrumented evidence ('type': 'device'), got '{ev_type}'."

    if has_engine_evidence and ev_type == "gradle_test":
        valid_tasks = passed_tasks or set()
        valid_ids = passed_test_ids or set()
        if ref not in valid_tasks and ref not in valid_ids:
            return f"{ac} ref '{ref}' not found in passing engine-generated test evidence."

    report_path = item.get("report_path")
    report_sha = item.get("report_sha256")
    if report_path and worktree_path is not None:
        rfile = (worktree_path / report_path).resolve()
        if not rfile.is_relative_to(worktree_path.resolve()) or not rfile.is_file():
            return f"{ac} referenced report_path '{report_path}' does not exist."
        actual_sha = _sha256_file(rfile)
        if report_sha and actual_sha != report_sha:
            return f"{ac} report_sha256 mismatch for '{report_path}'."
        if (
            engine_report_digests
            and report_path in engine_report_digests
            and actual_sha != engine_report_digests[report_path]
        ):
            return f"{ac} report '{report_path}' does not match engine-generated digest."

    return None


def validate_acceptance_evidence(
    spec_path: Path,
    verify_path: Path,
    expected_candidate_hash: str | None = None,
    worktree_path: Path | None = None,
    strict_candidate: bool = False,
    expected_spec_digest: str | None = None,
    engine_task_evidences: list[dict[str, Any]] | None = None,
    trust_mode: str = "advisory",
    authority_secret: str | None = None,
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
    actual_spec_digest = _sha256_file(spec_path)
    if expected_spec_digest and actual_spec_digest != expected_spec_digest:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="spec.md digest mismatch against pinned spec.",
            findings=[
                Finding(
                    severity="error",
                    message="spec.md digest mismatch.",
                    rule="spec.spec_digest_mismatch",
                )
            ],
        )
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
    verify_spec_digest = verify_data.get("spec_digest")
    if verify_spec_digest and verify_spec_digest != actual_spec_digest:
        return GateResult(
            gate="spec",
            passed=False,
            status="failed",
            summary="verify.json spec_digest does not match active spec.md.",
            findings=[
                Finding(
                    severity="error",
                    message="spec_digest mismatch in verify.json.",
                    rule="spec.spec_digest_mismatch",
                )
            ],
        )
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

    passed_tasks, passed_test_ids, engine_digests = _collect_engine_test_refs(
        worktree_path, engine_task_evidences
    )
    has_engine = bool(engine_task_evidences)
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
            actual_spec_digest=actual_spec_digest,
            passed_tasks=passed_tasks,
            passed_test_ids=passed_test_ids,
            engine_report_digests=engine_digests,
            has_engine_evidence=has_engine,
            trust_mode=trust_mode,
            authority_secret=authority_secret,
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
            "spec_digest": actual_spec_digest,
            "manual_exceptions": manual_exceptions,
        },
    )
