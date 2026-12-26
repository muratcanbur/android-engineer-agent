"""Spec-driven workflow state machine and git worktree manager."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aea.gates import run_gates_for_stage
from aea.gates.authority_gate import (
    AuthorityPolicyError,
    classify_path,
    compute_policy_digest,
    load_authority_policy,
    run_authority_gate,
)
from aea.models import (
    AuthorityDecision,
    GateResult,
    RunState,
    RunStatus,
    Stage,
    TaskSize,
    stages_for_size,
)
from aea.paths import is_internal_aea_path, is_within_root, normalize_rel_path
from aea.snapshot import ChangeSnapshot, SnapshotError, capture_snapshot, resolve_git_identity
from aea.verification.evidence import redact_secrets, redact_structure


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _resolve_trust_mode(explicit: str | None = None) -> str:
    mode = (explicit or os.environ.get("AEA_TRUST_MODE", "advisory")).strip().lower()
    if mode not in ("advisory", "enforced"):
        raise ValueError(f"Invalid trust_mode '{mode}'; must be 'advisory' or 'enforced'.")
    return mode


def _load_authority_secret() -> str | None:
    secret = os.environ.get("AEA_AUTHORITY_SECRET", "").strip()
    if secret:
        return secret
    key_file = os.environ.get("AEA_AUTHORITY_KEY_FILE", "").strip()
    if key_file:
        p = Path(key_file)
        if p.is_file():
            content = p.read_text(encoding="utf-8").strip()
            if content:
                return content
    return None


def sign_approval_attestation(
    secret: str,
    run_id: str,
    candidate_hash: str,
    policy_digest: str,
    paths: list[str],
    operator: str,
) -> str:
    """Compute an HMAC-SHA256 approval attestation bound to run, candidate, policy, and paths."""
    payload = json.dumps(
        {
            "kind": "approval",
            "run_id": run_id,
            "candidate_hash": candidate_hash,
            "policy_digest": policy_digest,
            "paths": sorted(paths),
            "operator": operator.strip(),
        },
        sort_keys=True,
    )
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def sign_review_attestation(
    secret: str,
    run_id: str,
    candidate_hash: str,
    policy_digest: str,
    verdict: str,
    reviewer: str,
) -> str:
    """Compute an HMAC-SHA256 review attestation bound to run, candidate, policy, and verdict."""
    payload = json.dumps(
        {
            "kind": "review",
            "run_id": run_id,
            "candidate_hash": candidate_hash,
            "policy_digest": policy_digest,
            "verdict": verdict.lower(),
            "reviewer": reviewer.strip(),
        },
        sort_keys=True,
    )
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _compute_state_mac(secret: str, state: RunState) -> str:
    data = state.to_dict()
    data.pop("state_mac", None)
    payload = json.dumps(data, sort_keys=True)
    return hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _verify_recorded_artifacts(
    repo_path: Path,
    state: RunState,
    snapshot: ChangeSnapshot | None = None,
) -> None:
    """Verify previously submitted stage artifacts match their recorded SHA-256 digests."""
    flow = stages_for_size(state.size)
    for idx, s in enumerate(flow):
        rec = state.artifact_records.get(s.value)
        if not rec:
            continue
        art_path = Path(rec.get("path", ""))
        expected_sha = rec.get("sha256", "")
        expected_cand = rec.get("candidate_hash", "")
        digest_ok = (
            bool(expected_sha) and art_path.is_file() and _hash_file(art_path) == expected_sha
        )
        cand_ok = True
        if snapshot is not None and expected_cand and s in (Stage.VERIFY, Stage.REVIEW):
            cand_ok = expected_cand == snapshot.candidate_hash
        if not (digest_ok and cand_ok):
            for ds in flow[idx:]:
                if ds.value in state.completed_stages:
                    state.completed_stages.remove(ds.value)
                state.artifact_records.pop(ds.value, None)
                state.artifacts.pop(ds.value, None)
            if Stage.VERIFY in flow[idx:]:
                state.verified_candidate_hash = ""
            if Stage.REVIEW in flow[idx:]:
                state.review_verdict = None
                state.review_record = {}
            state.current_stage = s
            state.status = RunStatus.BLOCKED
            save_run(repo_path, state)
            raise ValueError(
                f"Stage '{s.value}' artifact modified or missing after submission; "
                "downstream stages invalidated."
            )


def _run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


_RUN_ID_RE = re.compile(r"^run-\d{8}-\d{6}-[0-9a-f]{6}$")


def validate_run_id(run_id: str) -> str:
    """Validate run_id format and reject path traversal or special characters."""
    if not run_id or not _RUN_ID_RE.match(run_id):
        raise ValueError(f"Invalid run_id '{run_id}'.")
    return run_id


@contextmanager
def run_lock(repo_path: Path, run_id: str) -> Iterator[None]:
    """Acquire an exclusive file lock for a run to prevent concurrent state corruption."""
    validate_run_id(run_id)
    rdir = run_dir_for(repo_path, run_id)
    rdir.mkdir(parents=True, exist_ok=True)
    lock_path = rdir / "run.lock"
    with lock_path.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _runs_root(repo_path: Path) -> Path:
    return repo_path / ".aea" / "runs"


def run_dir_for(repo_path: Path, run_id: str) -> Path:
    validate_run_id(run_id)
    return _runs_root(repo_path) / run_id


def _validate_state_integrity(
    repo_resolved: Path,
    run_id: str,
    raw_text: str,
    source_name: str,
    *,
    strict_transitions: bool = False,
) -> RunState:
    try:
        raw_obj = json.loads(raw_text)
        state = RunState.from_dict(raw_obj)
    except (json.JSONDecodeError, TypeError, KeyError, ValueError) as exc:
        raise ValueError(f"Corrupt or invalid {source_name} for run '{run_id}': {exc}") from exc

    env_enforced = os.environ.get("AEA_TRUST_MODE", "").strip().lower() == "enforced"
    if state.trust_mode == "enforced" or env_enforced:
        secret = _load_authority_secret()
        if not secret:
            raise PermissionError(
                "Enforced trust mode requires an external authority key "
                "(AEA_AUTHORITY_SECRET or AEA_AUTHORITY_KEY_FILE)."
            )
        expected_mac = _compute_state_mac(secret, state)
        if not state.state_mac or not hmac.compare_digest(state.state_mac, expected_mac):
            raise PermissionError(
                f"State integrity check failed: forged or tampered {source_name}."
            )
    if state.run_id != run_id:
        raise ValueError(f"Run ID mismatch: expected '{run_id}', found '{state.run_id}'.")
    if Path(state.repo_path).resolve() != repo_resolved:
        raise ValueError(
            f"Repo path mismatch: expected '{repo_resolved}', found '{state.repo_path}'."
        )
    wt = Path(state.worktree_path).resolve()
    if not wt.exists():
        raise FileNotFoundError(f"Worktree path does not exist: {wt}")
    if wt != repo_resolved:
        expected_wt_root = (repo_resolved / ".aea" / "worktrees").resolve()
        if expected_wt_root not in wt.parents:
            raise ValueError(f"Worktree path escape detected: {wt}")
    branch_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=wt)
    if branch_res.returncode != 0 or branch_res.stdout.strip() != state.branch:
        raise ValueError(
            f"Worktree branch mismatch: expected '{state.branch}', "
            f"found '{branch_res.stdout.strip()}'."
        )
    if state.project_subpath:
        norm_sub = normalize_rel_path(state.project_subpath, allow_dot=True)
        if norm_sub != "." and not is_within_root(wt / norm_sub, wt):
            raise ValueError(f"Project subpath escape detected: {state.project_subpath}")

    if strict_transitions:
        expected_order = [s.value for s in stages_for_size(state.size)]
        if state.completed_stages != expected_order[: len(state.completed_stages)]:
            raise ValueError(
                f"Invalid stage transition order in {source_name}: {state.completed_stages}"
            )
        if state.status == RunStatus.COMPLETED:
            if Stage.DELIVER.value not in state.completed_stages or not state.delivered_tree:
                raise ValueError(
                    f"Refusing fabricated completed status in {source_name} without delivery."
                )
            if state.verified_tree and state.delivered_tree != state.verified_tree:
                raise ValueError(f"Candidate tree mismatch in {source_name}.")
            if state.reviewed_tree and state.delivered_tree != state.reviewed_tree:
                raise ValueError(f"Reviewed tree mismatch in {source_name}.")
        if state.policy_digest:
            policy = load_authority_policy(wt)
            if compute_policy_digest(policy) != state.policy_digest:
                raise ValueError(f"Authority policy digest mismatch in {source_name}.")
        for stage_name, rec in state.artifact_records.items():
            art_path = rec.get("path")
            art_sha = rec.get("sha256")
            if isinstance(art_path, str) and isinstance(art_sha, str):
                p = Path(art_path)
                if not p.is_file():
                    raise ValueError(
                        f"Missing recorded artifact for stage '{stage_name}' in {source_name}."
                    )
                actual_sha = hashlib.sha256(p.read_bytes()).hexdigest()
                if actual_sha != art_sha:
                    raise ValueError(
                        f"Artifact digest mismatch for stage '{stage_name}' in {source_name}."
                    )
    return state


def load_run(repo_path: Path, run_id: str) -> RunState:
    validate_run_id(run_id)
    repo_resolved = repo_path.resolve()
    state_file = run_dir_for(repo_resolved, run_id) / "state.json"
    if not state_file.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found at {state_file}")
    return _validate_state_integrity(
        repo_resolved,
        run_id,
        state_file.read_text(encoding="utf-8"),
        "state.json",
    )


def recover_run_state(repo_path: Path, run_id: str) -> RunState:
    """Validate and restore run state from state.json.bak without auto-resuming untrusted state."""
    validate_run_id(run_id)
    repo_resolved = repo_path.resolve()
    with run_lock(repo_resolved, run_id):
        run_dir = run_dir_for(repo_resolved, run_id)
        bak_file = run_dir / "state.json.bak"
        if not bak_file.exists():
            raise FileNotFoundError(f"Backup state not found at {bak_file}")
        recovered = _validate_state_integrity(
            repo_resolved,
            run_id,
            bak_file.read_text(encoding="utf-8"),
            "state.json.bak",
            strict_transitions=True,
        )
        state_file = run_dir / "state.json"
        tmp_file = run_dir / f"state.json.tmp.{os.getpid()}"
        payload = json.dumps(recovered.to_dict(), indent=2) + "\n"
        with tmp_file.open("w", encoding="utf-8") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_file, state_file)
        return recovered


def save_run(repo_path: Path, state: RunState) -> None:
    validate_run_id(state.run_id)
    state.updated_at = _now_iso()
    if state.gate_history:
        state.gate_history = redact_structure(state.gate_history)
    if state.trust_mode == "enforced":
        secret = _load_authority_secret()
        if not secret:
            raise PermissionError(
                "Enforced trust mode requires an external authority key "
                "(AEA_AUTHORITY_SECRET or AEA_AUTHORITY_KEY_FILE)."
            )
        state.state_mac = _compute_state_mac(secret, state)
    run_dir = run_dir_for(repo_path, state.run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    state_file = run_dir / "state.json"
    tmp_file = run_dir / f"state.json.tmp.{os.getpid()}"
    payload = json.dumps(state.to_dict(), indent=2) + "\n"
    if state_file.exists():
        (run_dir / "state.json.bak").write_text(
            state_file.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    with tmp_file.open("w", encoding="utf-8") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp_file, state_file)


def _resolve_project_subpath(repo_path: Path, project_subpath: str | None) -> str:
    if project_subpath is not None:
        norm = normalize_rel_path(project_subpath, allow_dot=True)
        if norm == ".":
            return ""
        target = repo_path / norm
        if not is_within_root(target, repo_path) or not target.is_dir():
            raise ValueError(
                f"Invalid project_subpath '{project_subpath}': "
                "must be an existing directory inside repository."
            )
        return norm

    has_root_gradle = any(
        (repo_path / f).exists()
        for f in ("settings.gradle.kts", "settings.gradle", "gradlew")
    )
    if not has_root_gradle:
        android_dir = repo_path / "android"
        if android_dir.is_dir() and any(
            (android_dir / f).exists()
            for f in ("settings.gradle.kts", "settings.gradle", "gradlew")
        ):
            return "android"
    return ""


def start_run(
    task: str,
    repo_path: Path,
    size: TaskSize = TaskSize.STANDARD,
    use_worktree: bool = True,
    allow_in_place: bool = False,
    trust_mode: str | None = None,
    project_subpath: str | None = None,
    on_dirty_baseline: str = "fail",
) -> RunState:
    """Initialize a new spec-driven run with fail-closed worktree isolation."""
    if on_dirty_baseline not in ("fail", "ignore", "carry_over"):
        raise ValueError(
            f"Invalid on_dirty_baseline '{on_dirty_baseline}'; "
            "must be 'fail', 'ignore', or 'carry_over'."
        )
    mode = _resolve_trust_mode(trust_mode)
    if mode == "enforced" and not _load_authority_secret():
        raise PermissionError(
            "Enforced trust mode requires an external authority secret "
            "(AEA_AUTHORITY_SECRET or AEA_AUTHORITY_KEY_FILE)."
        )
    repo_path = repo_path.resolve()
    git_check = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    if git_check.returncode != 0:
        raise SnapshotError(f"Cannot start run: '{repo_path}' is not a valid git repository.")
    base_sha, repo_identity = resolve_git_identity(repo_path)
    resolved_subpath = _resolve_project_subpath(repo_path, project_subpath)

    dirty_res = _run_git(["status", "--porcelain"], cwd=repo_path)
    if dirty_res.returncode != 0:
        raise RuntimeError("Failed to inspect git status for source repository.")
    is_dirty = bool(dirty_res.stdout.strip())
    baseline_warnings: list[str] = []

    run_id = f"run-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    run_dir = run_dir_for(repo_path, run_id)

    if use_worktree:
        if is_dirty:
            if on_dirty_baseline == "fail":
                raise RuntimeError(
                    "Source repository has uncommitted/dirty changes; "
                    "pass on_dirty_baseline='ignore' or 'carry_over' explicitly."
                )
            if on_dirty_baseline == "ignore":
                baseline_warnings.append(
                    "Dirty source repository ignored at run start; worktree starts at clean HEAD."
                )
            else:
                baseline_warnings.append(
                    "Dirty source repository changes carried over into isolated worktree."
                )

        branch = f"aea/{run_id}"
        candidate = repo_path / ".aea" / "worktrees" / run_id
        candidate.parent.mkdir(parents=True, exist_ok=True)
        res = _run_git(
            ["worktree", "add", "-b", branch, str(candidate)],
            cwd=repo_path,
        )
        if res.returncode != 0:
            raise RuntimeError(
                f"Failed to create isolated git worktree at '{candidate}': {res.stderr.strip()}"
            )
        worktree_path = candidate

        if is_dirty and on_dirty_baseline == "carry_over":
            diff_res = subprocess.run(
                ["git", "diff", "--binary", "HEAD"],
                cwd=repo_path,
                capture_output=True,
                check=False,
            )
            if diff_res.returncode == 0 and diff_res.stdout:
                subprocess.run(
                    ["git", "apply", "--allow-empty"],
                    cwd=worktree_path,
                    input=diff_res.stdout,
                    capture_output=True,
                    check=True,
                )
            untracked_res = subprocess.run(
                ["git", "ls-files", "-z", "--others", "--exclude-standard"],
                cwd=repo_path,
                capture_output=True,
                check=False,
            )
            if untracked_res.returncode == 0:
                for raw_item in untracked_res.stdout.split(b"\x00"):
                    if not raw_item:
                        continue
                    rel_u = raw_item.decode("utf-8", errors="surrogateescape")
                    if is_internal_aea_path(rel_u):
                        continue
                    src_u = repo_path / rel_u
                    dst_u = worktree_path / rel_u
                    if src_u.is_file():
                        dst_u.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_u, dst_u)
    else:
        if not allow_in_place:
            raise ValueError(
                "In-place mode requires explicit authorization (allow_in_place=True)."
            )
        if is_dirty:
            raise RuntimeError("Cannot start in-place run on a dirty repository.")
        branch_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
        if branch_res.returncode != 0:
            raise RuntimeError("Cannot determine current git branch for in-place run.")
        branch = branch_res.stdout.strip()
        worktree_path = repo_path

    run_dir.mkdir(parents=True, exist_ok=True)
    effective_policy = load_authority_policy(worktree_path, trusted_repo_path=repo_path)
    state = RunState(
        run_id=run_id,
        task=task,
        repo_path=str(repo_path),
        worktree_path=str(worktree_path),
        branch=branch,
        size=size,
        current_stage=Stage.UNDERSTAND,
        base_sha=base_sha,
        repo_identity=repo_identity,
        status=RunStatus.IN_PROGRESS,
        policy_digest=compute_policy_digest(effective_policy),
        trust_mode=mode,
        project_subpath=resolved_subpath,
        baseline_warnings=baseline_warnings,
        created_at=_now_iso(),
        updated_at=_now_iso(),
    )
    save_run(repo_path, state)
    return state


def _verify_policy_digest(
    repo_path: Path,
    state: RunState,
    snapshot: ChangeSnapshot | None = None,
) -> dict[str, list[str]]:
    """Verify the effective authority policy has not changed since run start."""
    changed = set(snapshot.changed_files) if snapshot is not None else None
    policy = load_authority_policy(
        Path(state.worktree_path),
        trusted_repo_path=repo_path,
        candidate_changed_files=changed,
    )
    if state.policy_digest and compute_policy_digest(policy) != state.policy_digest:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise AuthorityPolicyError("Authority policy changed after run start; run invalidated.")
    return policy


def _valid_approved_paths(state: RunState, snapshot: ChangeSnapshot | None) -> list[str]:
    """Return paths with valid, non-stale approval records bound to run and candidate_hash."""
    if snapshot is None:
        return []
    valid: list[str] = []
    for rec in state.approval_records:
        if not isinstance(rec, dict):
            continue
        if rec.get("run_id") != state.run_id:
            continue
        if rec.get("candidate_hash") != snapshot.candidate_hash:
            continue
        if not rec.get("operator"):
            continue
        paths = rec.get("paths", [])
        if isinstance(paths, list):
            for p in paths:
                if isinstance(p, str) and p not in valid:
                    valid.append(p)
    return valid


def approve_paths(
    repo_path: Path,
    run_id: str,
    paths: list[str] | None = None,
    operator: str = "operator",
    trusted_operator: bool = False,
    attestation: str | None = None,
) -> RunState:
    """Record trusted human approval bound to run_id and current candidate_hash."""
    if not trusted_operator:
        raise PermissionError(
            "Untrusted approval rejected: human approval must be granted by a trusted operator."
        )
    if not operator or not operator.strip():
        raise ValueError("Operator identity is required for approval.")

    with run_lock(repo_path, run_id):
        state = load_run(repo_path, run_id)
        if not state.pending_approvals:
            raise ValueError(f"Run '{run_id}' has no pending approvals.")

        targets = list(paths) if paths else list(state.pending_approvals)
        if not targets:
            raise ValueError("No approval paths specified.")

        unknown = [p for p in targets if p not in state.pending_approvals]
        if unknown:
            raise ValueError(f"Cannot approve non-pending path(s): {unknown}")

        snapshot = capture_snapshot(
            Path(state.worktree_path),
            base_sha=state.base_sha,
            repo_identity=state.repo_identity,
        )
        policy = _verify_policy_digest(repo_path, state, snapshot=snapshot)
        for p in targets:
            if classify_path(p, policy) == AuthorityDecision.FORBIDDEN:
                raise PermissionError(f"Forbidden path cannot be approved: '{p}'")

        token = (attestation or os.environ.get("AEA_APPROVAL_TOKEN", "")).strip()
        if state.trust_mode == "enforced":
            secret = _load_authority_secret()
            if not secret:
                raise PermissionError("Enforced trust mode requires an external authority key.")
            expected = sign_approval_attestation(
                secret=secret,
                run_id=state.run_id,
                candidate_hash=snapshot.candidate_hash,
                policy_digest=state.policy_digest,
                paths=targets,
                operator=operator.strip(),
            )
            if not token or not hmac.compare_digest(token, expected):
                raise PermissionError(
                    "Valid external approval attestation is required in enforced trust mode."
                )

        record: dict[str, Any] = {
            "run_id": state.run_id,
            "candidate_hash": snapshot.candidate_hash,
            "policy_digest": state.policy_digest,
            "paths": targets,
            "scope": f"stage:{state.current_stage.value}",
            "operator": operator.strip(),
            "granted_at": _now_iso(),
        }
        if token:
            record["attestation"] = token
        state.approval_records.append(record)
        for item in targets:
            if item not in state.approvals:
                state.approvals.append(item)
        state.pending_approvals = [p for p in state.pending_approvals if p not in targets]
        if not state.pending_approvals and state.status == RunStatus.AWAITING_APPROVAL:
            state.status = RunStatus.IN_PROGRESS
        save_run(repo_path, state)
        return state


def submit_stage(
    repo_path: Path,
    run_id: str,
    stage: Stage,
    artifact_path: Path | None = None,
    review_verdict: str | None = None,
    with_device: bool = False,
    implementer_id: str = "aea-implementer",
    reviewer: str = "aea-reviewer",
    review_context: str = "independent",
    review_attestation: str | None = None,
) -> tuple[RunState, list[GateResult]]:
    """Validate stage submission, run automated gates, and advance if all gates pass."""
    with run_lock(repo_path, run_id):
        return _submit_stage_locked(
            repo_path=repo_path,
            run_id=run_id,
            stage=stage,
            artifact_path=artifact_path,
            review_verdict=review_verdict,
            with_device=with_device,
            implementer_id=implementer_id,
            reviewer=reviewer,
            review_context=review_context,
            review_attestation=review_attestation,
        )


def _validate_stage_artifact(
    state: RunState,
    stage: Stage,
    artifact_path: Path | None,
    review_verdict: str | None,
) -> None:
    """Enforce required stage artifacts for standard/complex runs and review."""
    requires_doc = (
        state.size in (TaskSize.STANDARD, TaskSize.COMPLEX)
        and stage in (Stage.EXPLORE, Stage.SPEC, Stage.DESIGN)
    ) or stage == Stage.REVIEW

    if requires_doc:
        if artifact_path is None:
            raise ValueError(f"Stage '{stage.value}' requires an artifact file.")
        resolved = artifact_path.resolve()
        if not resolved.exists() or not resolved.read_text(encoding="utf-8").strip():
            raise ValueError(f"Stage '{stage.value}' artifact is missing or empty: {resolved}")
        if stage == Stage.SPEC and not re.search(
            r"\bAC-\d+\b",
            resolved.read_text(encoding="utf-8"),
        ):
            raise ValueError(
                "Spec artifact must define at least one numbered AC-<n> criterion."
            )

    if stage == Stage.REVIEW and (
        review_verdict is None or review_verdict.lower() not in ("approve", "request_changes")
    ):
        raise ValueError(
            "Review stage requires verdict 'approve' or 'request_changes'."
        )


def escalate_run(
    repo_path: Path,
    run_id: str,
    new_size: TaskSize,
    reason: str = "",
) -> RunState:
    """Escalate task complexity (trivial -> standard -> complex); downgrades are rejected."""
    order = {TaskSize.TRIVIAL: 0, TaskSize.STANDARD: 1, TaskSize.COMPLEX: 2}
    with run_lock(repo_path, run_id):
        state = load_run(repo_path, run_id)
        if order[new_size] <= order[state.size]:
            raise ValueError(
                f"Cannot escalate from '{state.size.value}' to '{new_size.value}'."
            )
        was_trivial = state.size == TaskSize.TRIVIAL
        state.size = new_size
        if was_trivial and state.current_stage in (
            Stage.IMPLEMENT,
            Stage.VERIFY,
            Stage.REVIEW,
            Stage.DELIVER,
        ):
            state.current_stage = Stage.EXPLORE
            for s in (
                Stage.EXPLORE.value,
                Stage.SPEC.value,
                Stage.DESIGN.value,
                Stage.IMPLEMENT.value,
                Stage.VERIFY.value,
                Stage.REVIEW.value,
            ):
                if s in state.completed_stages:
                    state.completed_stages.remove(s)
                state.artifact_records.pop(s, None)
            state.review_verdict = None
        if reason:
            state.gate_history.setdefault("escalation", []).append(
                {"to": new_size.value, "reason": reason, "at": _now_iso()}
            )
        save_run(repo_path, state)
        return state


def _submit_stage_locked(
    repo_path: Path,
    run_id: str,
    stage: Stage,
    artifact_path: Path | None = None,
    review_verdict: str | None = None,
    with_device: bool = False,
    implementer_id: str = "aea-implementer",
    reviewer: str = "aea-reviewer",
    review_context: str = "independent",
    review_attestation: str | None = None,
) -> tuple[RunState, list[GateResult]]:
    state = load_run(repo_path, run_id)
    if stage == Stage.DELIVER:
        raise ValueError("Stage 'deliver' can only be completed via deliver_run().")
    if state.current_stage != stage:
        raise ValueError(
            f"Run '{run_id}' is at stage '{state.current_stage.value}', "
            f"cannot submit '{stage.value}'"
        )

    _validate_stage_artifact(state, stage, artifact_path, review_verdict)
    effective_artifact: Path | None = None
    if artifact_path is not None:
        effective_artifact = artifact_path.resolve()
        state.artifacts[stage.value] = str(effective_artifact)
    elif stage == Stage.VERIFY:
        default_verify = run_dir_for(repo_path, run_id) / "verify.json"
        if default_verify.exists():
            effective_artifact = default_verify.resolve()
            state.artifacts[stage.value] = str(effective_artifact)

    if stage == Stage.IMPLEMENT:
        state.implementer_id = implementer_id.strip() or "aea-implementer"

    if stage == Stage.REVIEW:
        if not reviewer or not reviewer.strip():
            raise ValueError("Reviewer identity is required.")
        if state.implementer_id and reviewer.strip() == state.implementer_id:
            raise PermissionError(
                f"Implementer '{state.implementer_id}' cannot self-certify review."
            )
        if review_verdict is not None:
            state.review_verdict = review_verdict.lower()

    snapshot: ChangeSnapshot | None = None
    if stage in (Stage.IMPLEMENT, Stage.VERIFY, Stage.REVIEW):
        snapshot = capture_snapshot(
            Path(state.worktree_path),
            base_sha=state.base_sha,
            repo_identity=state.repo_identity,
        )

    _verify_recorded_artifacts(repo_path, state, snapshot=snapshot)
    _verify_policy_digest(repo_path, state, snapshot=snapshot)

    effective_approvals = _valid_approved_paths(state, snapshot)
    results = run_gates_for_stage(
        stage=stage,
        worktree_path=Path(state.worktree_path),
        run_dir=run_dir_for(repo_path, run_id),
        approvals=effective_approvals,
        artifacts=state.artifacts,
        with_device=with_device,
        snapshot=snapshot,
        trusted_repo_path=repo_path,
        require_spec=state.size in (TaskSize.STANDARD, TaskSize.COMPLEX),
        project_subpath=state.project_subpath,
    )
    state.gate_history[stage.value] = [r.to_dict() for r in results]

    needs_approval: list[str] = []
    for r in results:
        if r.status == "approval_required":
            needs_approval.extend(r.evidence.get("approval_required_files", []))

    if needs_approval:
        state.pending_approvals = sorted(set(needs_approval))
        state.status = RunStatus.AWAITING_APPROVAL
        save_run(repo_path, state)
        return state, results

    # Rework transition on rejected review or stale candidate at review
    if stage == Stage.REVIEW and state.review_verdict == "request_changes":
        state.current_stage = Stage.IMPLEMENT
        state.review_verdict = None
        state.review_record = {}
        state.verified_candidate_hash = ""
        state.artifacts.pop("verify", None)
        state.artifact_records.pop("verify", None)
        state.artifact_records.pop("review", None)
        for s in (Stage.IMPLEMENT.value, Stage.VERIFY.value, Stage.REVIEW.value):
            if s in state.completed_stages:
                state.completed_stages.remove(s)
        state.status = RunStatus.IN_PROGRESS
        save_run(repo_path, state)
        return state, results

    if (
        stage == Stage.REVIEW
        and snapshot is not None
        and snapshot.candidate_hash != state.verified_candidate_hash
    ):
        state.current_stage = Stage.VERIFY
        state.review_verdict = None
        state.review_record = {}
        state.verified_candidate_hash = ""
        if Stage.VERIFY.value in state.completed_stages:
            state.completed_stages.remove(Stage.VERIFY.value)
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError(
            "Candidate changed after verify; stale verification cannot be reviewed."
        )

    all_passed = all(r.passed for r in results)
    if stage == Stage.REVIEW and state.review_verdict != "approve":
        all_passed = False

    if not all_passed:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        return state, results

    if stage == Stage.VERIFY and snapshot is not None:
        state.verified_candidate_hash = snapshot.candidate_hash

    if stage == Stage.REVIEW and snapshot is not None and state.review_verdict == "approve":
        rev_token = (review_attestation or os.environ.get("AEA_REVIEW_TOKEN", "")).strip()
        if state.trust_mode == "enforced":
            secret = _load_authority_secret()
            if not secret:
                raise PermissionError("Enforced trust mode requires an external authority key.")
            expected_rev = sign_review_attestation(
                secret=secret,
                run_id=state.run_id,
                candidate_hash=snapshot.candidate_hash,
                policy_digest=state.policy_digest,
                verdict="approve",
                reviewer=reviewer.strip(),
            )
            if not rev_token or not hmac.compare_digest(rev_token, expected_rev):
                raise PermissionError(
                    "Valid external review attestation is required in enforced trust mode."
                )
        state.review_record = {
            "reviewer": reviewer.strip(),
            "context": review_context.strip() or "independent",
            "verdict": "approve",
            "candidate_hash": snapshot.candidate_hash,
            "tree_sha": snapshot.tree_sha,
            "policy_digest": state.policy_digest,
            "reviewed_at": _now_iso(),
        }
        if rev_token:
            state.review_record["attestation"] = rev_token

    if effective_artifact is not None and effective_artifact.is_file():
        state.artifact_records[stage.value] = {
            "path": str(effective_artifact),
            "sha256": _hash_file(effective_artifact),
            "stage": stage.value,
            "candidate_hash": snapshot.candidate_hash if snapshot else "",
            "recorded_at": _now_iso(),
        }

    state.status = RunStatus.IN_PROGRESS
    if stage.value not in state.completed_stages:
        state.completed_stages.append(stage.value)

    flow = stages_for_size(state.size)
    idx = flow.index(stage)
    if idx + 1 < len(flow):
        state.current_stage = flow[idx + 1]
    else:
        state.status = RunStatus.COMPLETED

    save_run(repo_path, state)
    return state, results


def build_review_packet(repo_path: Path, run_id: str) -> dict[str, Any]:
    """Assemble the independent review packet (diff, spec, conventions, gate evidence)."""
    state = load_run(repo_path, run_id)
    worktree = Path(state.worktree_path)
    snapshot = capture_snapshot(
        worktree,
        base_sha=state.base_sha,
        repo_identity=state.repo_identity,
    )
    _verify_recorded_artifacts(repo_path, state, snapshot=snapshot)
    _verify_policy_digest(repo_path, state, snapshot=snapshot)

    spec_text = ""
    if "spec" in state.artifacts and Path(state.artifacts["spec"]).exists():
        spec_text = Path(state.artifacts["spec"]).read_text(encoding="utf-8")

    conventions: dict[str, str] = {}
    for name in ("AGENTS.md", "CLAUDE.md", "GEMINI.md"):
        candidate = worktree / name
        if candidate.exists():
            conventions[name] = candidate.read_text(encoding="utf-8")[:4000]

    return {
        "run_id": state.run_id,
        "task": state.task,
        "size": state.size.value,
        "branch": state.branch,
        "base_sha": snapshot.base_sha,
        "repo_identity": snapshot.repo_identity,
        "candidate_hash": snapshot.candidate_hash,
        "worktree_path": state.worktree_path,
        "changed_files": list(snapshot.changed_files),
        "deleted_files": list(snapshot.deleted_files),
        "renamed_files": [list(pair) for pair in snapshot.renamed_files],
        "diff": snapshot.diff_text,
        "spec": spec_text,
        "conventions": conventions,
        "gate_history": state.gate_history,
    }


def deliver_run(repo_path: Path, run_id: str, commit_message: str | None = None) -> RunState:
    """Finalize run at deliver stage: commit on run branch and write evidence report."""
    with run_lock(repo_path, run_id):
        return _deliver_run_locked(repo_path, run_id, commit_message=commit_message)


def _deliver_run_locked(
    repo_path: Path,
    run_id: str,
    commit_message: str | None = None,
) -> RunState:
    state = load_run(repo_path, run_id)
    if state.current_stage != Stage.DELIVER:
        raise ValueError(f"Run '{run_id}' must be at 'deliver' stage (at '{state.current_stage}')")
    required_prior = [s.value for s in stages_for_size(state.size) if s != Stage.DELIVER]
    missing_stages = [s for s in required_prior if s not in state.completed_stages]
    if missing_stages:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError(
            f"Cannot deliver with incomplete prior stages {missing_stages}; transition blocked."
        )
    for req_gate_stage in (Stage.IMPLEMENT.value, Stage.VERIFY.value):
        entries = state.gate_history.get(req_gate_stage, [])
        if not entries or not all(g.get("passed") is True for g in entries):
            state.status = RunStatus.BLOCKED
            save_run(repo_path, state)
            raise ValueError(
                f"Cannot deliver without passing gate history for '{req_gate_stage}'."
            )
    if state.review_verdict != "approve" or state.review_record.get("verdict") != "approve":
        raise ValueError("Cannot deliver without an 'approve' review record.")

    worktree = Path(state.worktree_path)
    snapshot = capture_snapshot(
        worktree,
        base_sha=state.base_sha,
        repo_identity=state.repo_identity,
    )
    if snapshot.candidate_hash != state.verified_candidate_hash:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError("Candidate changed after verification; delivery blocked.")
    if snapshot.candidate_hash != state.review_record.get("candidate_hash"):
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError("Candidate changed after review; delivery blocked.")
    _verify_recorded_artifacts(repo_path, state, snapshot=snapshot)
    _verify_policy_digest(repo_path, state, snapshot=snapshot)

    for gate_stage in (Stage.VERIFY.value, Stage.REVIEW.value):
        for gate_entry in state.gate_history.get(gate_stage, []):
            gate_hash = gate_entry.get("evidence", {}).get("candidate_hash")
            if gate_hash and gate_hash != snapshot.tree_sha:
                state.status = RunStatus.BLOCKED
                save_run(repo_path, state)
                raise ValueError(
                    f"Gate '{gate_entry.get('gate')}' candidate_hash mismatch; delivery blocked."
                )

    auth_res = run_authority_gate(
        worktree,
        approvals=_valid_approved_paths(state, snapshot),
        snapshot=snapshot,
        trusted_repo_path=repo_path,
    )
    if not auth_res.passed:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError(f"Pre-commit authority check failed: {auth_res.summary}")

    head_commit_res = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=worktree)
    head_tree_res = _run_git(["rev-parse", "--verify", "HEAD^{tree}"], cwd=worktree)
    if head_commit_res.returncode != 0 or head_tree_res.returncode != 0:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise RuntimeError("Delivery pre-check failed: cannot resolve HEAD commit or tree.")

    head_commit_sha = head_commit_res.stdout.strip()
    head_tree_sha = head_tree_res.stdout.strip()

    if snapshot.tree_sha != head_tree_sha:
        msg = commit_message or f"aea({state.run_id}): {state.task[:60]}"
        commit_res = _run_git(
            ["commit-tree", snapshot.tree_sha, "-p", head_commit_sha, "-m", msg],
            cwd=worktree,
        )
        if commit_res.returncode != 0:
            state.status = RunStatus.BLOCKED
            save_run(repo_path, state)
            raise RuntimeError(f"git commit-tree failed: {commit_res.stderr.strip()}")
        new_commit_sha = commit_res.stdout.strip()
        ref_res = _run_git(
            ["update-ref", f"refs/heads/{state.branch}", new_commit_sha, head_commit_sha],
            cwd=worktree,
        )
        if ref_res.returncode != 0:
            state.status = RunStatus.BLOCKED
            save_run(repo_path, state)
            raise RuntimeError(f"git update-ref failed: {ref_res.stderr.strip()}")
        _run_git(["reset", "--mixed", "--quiet", "HEAD"], cwd=worktree)

    head_sha = _run_git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=worktree)
    head_tree = _run_git(["rev-parse", "--verify", "HEAD^{tree}"], cwd=worktree)
    branch_now = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=worktree)
    if (
        head_sha.returncode != 0
        or head_tree.returncode != 0
        or branch_now.stdout.strip() != state.branch
        or head_tree.stdout.strip() != snapshot.tree_sha
        or head_tree.stdout.strip() != state.verified_candidate_hash
        or head_tree.stdout.strip() != state.review_record.get("candidate_hash")
    ):
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise RuntimeError(
            "Delivery post-check failed: branch or HEAD tree mismatch detected."
        )

    report_path = run_dir_for(repo_path, run_id) / "report.md"
    lines = [
        f"# Delivery Report: {state.run_id}",
        "",
        f"- **Task**: {state.task}",
        f"- **Branch**: `{state.branch}`",
        f"- **Commit**: `{head_sha.stdout.strip()}`",
        f"- **Tree SHA**: `{head_tree.stdout.strip()}`",
        f"- **Candidate Hash**: `{snapshot.candidate_hash}`",
        f"- **Trust Mode**: `{state.trust_mode}`",
        f"- **Size**: `{state.size.value}`",
        f"- **Reviewer**: `{state.review_record.get('reviewer')}` "
        f"({state.review_record.get('context')})",
        f"- **Review Verdict**: `{state.review_verdict}`",
        "",
        "## Completed Stages",
        *[f"- `{s}`" for s in state.completed_stages],
        "",
        "## Gate Evidence",
    ]
    for stage_name, gates in state.gate_history.items():
        lines.append(f"### Stage `{stage_name}`")
        for g in gates:
            lines.append(f"- **{g['gate']}**: `{g['status']}` — {g['summary']}")
    report_path.write_text(redact_secrets("\n".join(lines) + "\n"), encoding="utf-8")

    state.artifacts["report"] = str(report_path)
    if Stage.DELIVER.value not in state.completed_stages:
        state.completed_stages.append(Stage.DELIVER.value)
    state.status = RunStatus.COMPLETED
    save_run(repo_path, state)
    return state
