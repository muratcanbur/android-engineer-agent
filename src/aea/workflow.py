"""Spec-driven workflow state machine and git worktree manager."""

from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aea.gates import run_gates_for_stage
from aea.gates.authority_gate import classify_path, load_authority_policy, run_authority_gate
from aea.gates.security_gate import run_security_gate
from aea.models import (
    AuthorityDecision,
    GateResult,
    RunState,
    RunStatus,
    Stage,
    TaskSize,
    stages_for_size,
)
from aea.snapshot import (
    ChangeSnapshot,
    SnapshotError,
    capture_snapshot,
    diff_trees,
    resolve_git_identity,
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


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


def load_run(repo_path: Path, run_id: str) -> RunState:
    validate_run_id(run_id)
    repo_resolved = repo_path.resolve()
    state_file = run_dir_for(repo_resolved, run_id) / "state.json"
    if not state_file.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found at {state_file}")
    state = RunState.from_dict(json.loads(state_file.read_text(encoding="utf-8")))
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
    return state


def save_run(repo_path: Path, state: RunState) -> None:
    validate_run_id(state.run_id)
    state.updated_at = _now_iso()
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


def start_run(
    task: str,
    repo_path: Path,
    size: TaskSize = TaskSize.STANDARD,
    use_worktree: bool = True,
    allow_in_place: bool = False,
) -> RunState:
    """Initialize a new spec-driven run with fail-closed worktree isolation."""
    repo_path = repo_path.resolve()
    git_check = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    if git_check.returncode != 0:
        raise SnapshotError(f"Cannot start run: '{repo_path}' is not a valid git repository.")
    base_sha, repo_identity = resolve_git_identity(repo_path)

    run_id = f"run-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    run_dir = run_dir_for(repo_path, run_id)

    if use_worktree:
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
    else:
        if not allow_in_place:
            raise ValueError(
                "In-place mode requires explicit authorization (allow_in_place=True)."
            )
        dirty_res = _run_git(["status", "--porcelain"], cwd=repo_path)
        if dirty_res.returncode != 0 or dirty_res.stdout.strip():
            raise RuntimeError("Cannot start in-place run on a dirty repository.")
        branch_res = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_path)
        if branch_res.returncode != 0:
            raise RuntimeError("Cannot determine current git branch for in-place run.")
        branch = branch_res.stdout.strip()
        worktree_path = repo_path

    run_dir.mkdir(parents=True, exist_ok=True)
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
        created_at=_now_iso(),
        updated_at=_now_iso(),
    )
    save_run(repo_path, state)
    return state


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
        policy = load_authority_policy(Path(state.worktree_path), base_sha=state.base_sha)
        for p in targets:
            if classify_path(p, policy) == AuthorityDecision.FORBIDDEN:
                raise PermissionError(f"Forbidden path cannot be approved: '{p}'")

        state.approval_records.append(
            {
                "run_id": state.run_id,
                "candidate_hash": snapshot.candidate_hash,
                "paths": targets,
                "scope": f"stage:{state.current_stage.value}",
                "operator": operator.strip(),
                "granted_at": _now_iso(),
            }
        )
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
    if artifact_path is not None:
        state.artifacts[stage.value] = str(artifact_path.resolve())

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

    effective_approvals = _valid_approved_paths(state, snapshot)
    results = run_gates_for_stage(
        stage=stage,
        worktree_path=Path(state.worktree_path),
        run_dir=run_dir_for(repo_path, run_id),
        approvals=effective_approvals,
        artifacts=state.artifacts,
        with_device=with_device,
        snapshot=snapshot,
        require_spec=state.size in (TaskSize.STANDARD, TaskSize.COMPLEX),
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
        state.review_record = {
            "reviewer": reviewer.strip(),
            "context": review_context.strip() or "independent",
            "verdict": "approve",
            "candidate_hash": snapshot.candidate_hash,
            "reviewed_at": _now_iso(),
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


def _check_branch_history(worktree: Path, base_sha: str) -> None:
    """Block delivery when a commit already on the branch holds content the gates would reject.

    Review only sees the final candidate, so a file that was committed and later removed would
    otherwise stay in the delivered history unnoticed.
    """
    policy = load_authority_policy(worktree, base_sha=base_sha)
    listed = _run_git(["rev-list", f"{base_sha}..HEAD"], cwd=worktree)
    if listed.returncode != 0:
        raise RuntimeError(f"Cannot list branch commits: {listed.stderr.strip()}")
    for commit in listed.stdout.split():
        diff = diff_trees(worktree, base_sha, commit)
        paths = {*diff.changed, *(p for pair in diff.renamed for p in pair)}
        forbidden = sorted(
            p for p in paths if classify_path(p, policy) == AuthorityDecision.FORBIDDEN
        )
        security = run_security_gate(
            worktree, added_lines={k: list(v) for k, v in diff.added_lines.items()}
        )
        if forbidden or not security.passed:
            reason = f"forbidden files {forbidden}" if forbidden else security.summary
            raise ValueError(
                f"Commit {commit[:12]} on the run branch is not deliverable: {reason} "
                "Rewrite the branch history without it."
            )


def _commit_tree(worktree: Path, branch: str, tree_sha: str, message: str) -> None:
    """Commit exactly tree_sha on branch, or leave the branch where it was."""
    branch_now = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=worktree)
    if branch_now.returncode != 0 or branch_now.stdout.strip() != branch:
        raise RuntimeError(f"Worktree is not on the run branch '{branch}'.")
    before = _run_git(["rev-parse", "--verify", "HEAD"], cwd=worktree).stdout.strip()

    # Replace whatever is staged: only the reviewed tree may be committed.
    read_res = _run_git(["read-tree", tree_sha], cwd=worktree)
    if read_res.returncode != 0:
        raise RuntimeError(f"git read-tree failed: {read_res.stderr.strip()}")
    _run_git(["update-index", "-q", "--refresh"], cwd=worktree)

    if _run_git(["rev-parse", "HEAD^{tree}"], cwd=worktree).stdout.strip() != tree_sha:
        commit_res = _run_git(["commit", "-m", message], cwd=worktree)
        if commit_res.returncode != 0:
            detail = commit_res.stderr.strip() or commit_res.stdout.strip()
            raise RuntimeError(f"git commit failed: {detail}")

    # A commit hook may have changed the content after review.
    after = _run_git(["rev-parse", "HEAD^{tree}"], cwd=worktree).stdout.strip()
    if after != tree_sha:
        _run_git(["reset", "--soft", before], cwd=worktree)
        raise RuntimeError(
            "Committed content differs from the reviewed candidate (a commit hook changed it); "
            "the commit was undone."
        )


def _deliver_run_locked(
    repo_path: Path,
    run_id: str,
    commit_message: str | None = None,
) -> RunState:
    state = load_run(repo_path, run_id)
    if state.current_stage != Stage.DELIVER:
        raise ValueError(f"Run '{run_id}' must be at 'deliver' stage (at '{state.current_stage}')")
    if state.review_verdict != "approve" or state.review_record.get("verdict") != "approve":
        raise ValueError("Cannot deliver without an 'approve' review record.")

    worktree = Path(state.worktree_path)
    snapshot = capture_snapshot(
        worktree,
        base_sha=state.base_sha,
        repo_identity=state.repo_identity,
        persist_objects=True,
    )
    if snapshot.candidate_hash != state.verified_candidate_hash:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError("Candidate changed after verification; delivery blocked.")
    if snapshot.candidate_hash != state.review_record.get("candidate_hash"):
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError("Candidate changed after review; delivery blocked.")

    auth_res = run_authority_gate(
        worktree,
        approvals=_valid_approved_paths(state, snapshot),
        snapshot=snapshot,
    )
    if not auth_res.passed:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise ValueError(f"Pre-commit authority check failed: {auth_res.summary}")

    try:
        _check_branch_history(worktree, state.base_sha)
        _commit_tree(
            worktree,
            branch=state.branch,
            tree_sha=snapshot.tree_sha,
            message=commit_message or f"aea({state.run_id}): {state.task[:60]}",
        )
    except (RuntimeError, ValueError):
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise

    head_sha = _run_git(["rev-parse", "--verify", "HEAD"], cwd=worktree)
    branch_now = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], cwd=worktree)
    if head_sha.returncode != 0 or branch_now.stdout.strip() != state.branch:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        raise RuntimeError("Delivery post-check failed: branch or HEAD verification failed.")

    report_path = run_dir_for(repo_path, run_id) / "report.md"
    lines = [
        f"# Delivery Report: {state.run_id}",
        "",
        f"- **Task**: {state.task}",
        f"- **Branch**: `{state.branch}`",
        f"- **Commit**: `{head_sha.stdout.strip()}`",
        f"- **Candidate Hash**: `{snapshot.candidate_hash}`",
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
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    state.artifacts["report"] = str(report_path)
    if Stage.DELIVER.value not in state.completed_stages:
        state.completed_stages.append(Stage.DELIVER.value)
    state.status = RunStatus.COMPLETED
    save_run(repo_path, state)
    return state
