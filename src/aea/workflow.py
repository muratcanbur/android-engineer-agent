"""Spec-driven workflow state machine and git worktree manager."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aea.gates import run_gates_for_stage
from aea.models import GateResult, RunState, RunStatus, Stage, TaskSize, stages_for_size
from aea.snapshot import ChangeSnapshot, SnapshotError, capture_snapshot, resolve_git_identity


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


def _runs_root(repo_path: Path) -> Path:
    return repo_path / ".aea" / "runs"


def run_dir_for(repo_path: Path, run_id: str) -> Path:
    return _runs_root(repo_path) / run_id


def load_run(repo_path: Path, run_id: str) -> RunState:
    state_file = run_dir_for(repo_path, run_id) / "state.json"
    if not state_file.exists():
        raise FileNotFoundError(f"Run '{run_id}' not found at {state_file}")
    return RunState.from_dict(json.loads(state_file.read_text(encoding="utf-8")))


def save_run(repo_path: Path, state: RunState) -> None:
    state.updated_at = _now_iso()
    run_dir = run_dir_for(repo_path, state.run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "state.json").write_text(
        json.dumps(state.to_dict(), indent=2) + "\n",
        encoding="utf-8",
    )


def start_run(
    task: str,
    repo_path: Path,
    size: TaskSize = TaskSize.STANDARD,
    use_worktree: bool = True,
) -> RunState:
    """Initialize a new spec-driven run, optionally creating an isolated git worktree."""
    repo_path = repo_path.resolve()
    git_check = _run_git(["rev-parse", "--is-inside-work-tree"], cwd=repo_path)
    if git_check.returncode != 0:
        raise SnapshotError(f"Cannot start run: '{repo_path}' is not a valid git repository.")
    base_sha, repo_identity = resolve_git_identity(repo_path)

    run_id = f"run-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    branch = f"aea/{run_id}"
    run_dir = run_dir_for(repo_path, run_id)
    run_dir.mkdir(parents=True, exist_ok=True)

    worktree_path = repo_path
    if use_worktree:
        candidate = repo_path / ".aea" / "worktrees" / run_id
        candidate.parent.mkdir(parents=True, exist_ok=True)
        res = _run_git(
            ["worktree", "add", "-b", branch, str(candidate)],
            cwd=repo_path,
        )
        if res.returncode == 0:
            worktree_path = candidate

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


def approve_paths(repo_path: Path, run_id: str, paths: list[str] | None = None) -> RunState:
    """Record human approval for pending or specified approval_required paths."""
    state = load_run(repo_path, run_id)
    targets = paths if paths else list(state.pending_approvals)
    for item in targets:
        if item not in state.approvals:
            state.approvals.append(item)
    state.pending_approvals = [p for p in state.pending_approvals if p not in state.approvals]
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
) -> tuple[RunState, list[GateResult]]:
    """Validate stage submission, run automated gates, and advance if all gates pass."""
    state = load_run(repo_path, run_id)
    if state.current_stage != stage:
        raise ValueError(
            f"Run '{run_id}' is at stage '{state.current_stage.value}', "
            f"cannot submit '{stage.value}'"
        )

    if artifact_path is not None:
        resolved = artifact_path.resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Stage artifact not found: {resolved}")
        state.artifacts[stage.value] = str(resolved)

    if stage == Stage.REVIEW and review_verdict is not None:
        state.review_verdict = review_verdict.lower()

    snapshot: ChangeSnapshot | None = None
    if stage in (Stage.IMPLEMENT, Stage.VERIFY, Stage.REVIEW):
        snapshot = capture_snapshot(
            Path(state.worktree_path),
            base_sha=state.base_sha,
            repo_identity=state.repo_identity,
        )

    results = run_gates_for_stage(
        stage=stage,
        worktree_path=Path(state.worktree_path),
        run_dir=run_dir_for(repo_path, run_id),
        approvals=state.approvals,
        artifacts=state.artifacts,
        with_device=with_device,
        snapshot=snapshot,
        trusted_repo_path=repo_path,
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

    all_passed = all(r.passed for r in results)
    if stage == Stage.REVIEW and state.review_verdict != "approve":
        all_passed = False

    if not all_passed:
        state.status = RunStatus.BLOCKED
        save_run(repo_path, state)
        return state, results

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
    state = load_run(repo_path, run_id)
    if state.current_stage != Stage.DELIVER:
        raise ValueError(f"Run '{run_id}' must be at 'deliver' stage (at '{state.current_stage}')")
    if state.review_verdict != "approve":
        raise ValueError("Cannot deliver without an 'approve' review verdict.")

    worktree = Path(state.worktree_path)
    status_res = _run_git(["status", "--porcelain"], cwd=worktree)
    if status_res.stdout.strip():
        _run_git(["add", "-A"], cwd=worktree)
        msg = commit_message or f"aea({state.run_id}): {state.task[:60]}"
        _run_git(["commit", "-m", msg], cwd=worktree)

    report_path = run_dir_for(repo_path, run_id) / "report.md"
    lines = [
        f"# Delivery Report: {state.run_id}",
        "",
        f"- **Task**: {state.task}",
        f"- **Branch**: `{state.branch}`",
        f"- **Size**: `{state.size.value}`",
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
