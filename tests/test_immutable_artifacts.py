"""Regression tests for immutable stage artifact digest binding (#37)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import deliver_run, load_run, run_dir_for, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    (repo / "gradlew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (repo / "gradlew").chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def _setup_standard_to_implement(repo: Path) -> tuple[str, Path]:
    state = start_run("Standard task", repo_path=repo, size=TaskSize.STANDARD)
    rdir = run_dir_for(repo, state.run_id)
    (rdir / "understand.md").write_text("# Understand\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=rdir / "understand.md")
    (rdir / "explore.md").write_text("# Explore\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.EXPLORE, artifact_path=rdir / "explore.md")
    spec = rdir / "spec.md"
    spec.write_text("- AC-1: Feature works\n- AC-2: Tests pass\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.SPEC, artifact_path=spec)
    (rdir / "design.md").write_text("# Design\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.DESIGN, artifact_path=rdir / "design.md")
    wt = Path(state.worktree_path)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    return state.run_id, rdir


def _write_verify_json(
    rdir: Path, criteria: list[str], candidate_hash: str = ""
) -> Path:
    vj = rdir / "verify.json"
    payload: dict[str, object] = {
        "criteria_evidence": {
            c: {"type": "command", "ref": "./gradlew test", "passed": True}
            for c in criteria
        }
    }
    if candidate_hash:
        payload["candidate_hash"] = candidate_hash
    vj.write_text(json.dumps(payload), encoding="utf-8")
    return vj


def test_edited_spec_and_removed_ac_invalidates_downstream_and_allows_rework(
    tmp_path: Path,
) -> None:
    _init_repo(tmp_path)
    run_id, rdir = _setup_standard_to_implement(tmp_path)
    spec = rdir / "spec.md"

    # Tamper spec.md after DESIGN by removing AC-2
    from aea.snapshot import capture_snapshot

    st_cur = load_run(tmp_path, run_id)
    cand = capture_snapshot(
        Path(st_cur.worktree_path),
        base_sha=st_cur.base_sha,
        repo_identity=st_cur.repo_identity,
    ).candidate_hash
    spec.write_text("- AC-1: Feature works\n", encoding="utf-8")
    vj = _write_verify_json(rdir, ["AC-1"], candidate_hash=cand)

    with pytest.raises(ValueError, match="artifact.*modified|invalidated"):
        submit_stage(tmp_path, run_id, Stage.VERIFY, artifact_path=vj)

    after = load_run(tmp_path, run_id)
    assert after.status == RunStatus.BLOCKED
    assert after.current_stage == Stage.SPEC
    assert "design" not in after.completed_stages
    assert "implement" not in after.completed_stages

    # Legitimate rework from SPEC forward must succeed
    submit_stage(tmp_path, run_id, Stage.SPEC, artifact_path=spec)
    submit_stage(tmp_path, run_id, Stage.DESIGN, artifact_path=rdir / "design.md")
    submit_stage(tmp_path, run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, run_id, Stage.VERIFY, artifact_path=vj)
    review_md = rdir / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED


def test_substituted_verify_evidence_invalidates_verify(tmp_path: Path) -> None:
    from aea.snapshot import capture_snapshot

    _init_repo(tmp_path)
    run_id, rdir = _setup_standard_to_implement(tmp_path)
    st_cur = load_run(tmp_path, run_id)
    cand = capture_snapshot(
        Path(st_cur.worktree_path),
        base_sha=st_cur.base_sha,
        repo_identity=st_cur.repo_identity,
    ).candidate_hash
    vj = _write_verify_json(rdir, ["AC-1", "AC-2"], candidate_hash=cand)
    submit_stage(tmp_path, run_id, Stage.VERIFY, artifact_path=vj)

    # Substitute verify.json after VERIFY
    _write_verify_json(rdir, ["AC-1"], candidate_hash=cand)
    review_md = rdir / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")

    with pytest.raises(ValueError, match="artifact.*modified|invalidated"):
        submit_stage(
            tmp_path,
            run_id,
            Stage.REVIEW,
            artifact_path=review_md,
            review_verdict="approve",
        )

    after = load_run(tmp_path, run_id)
    assert after.status == RunStatus.BLOCKED
    assert after.current_stage == Stage.VERIFY
    assert "verify" not in after.completed_stages
    assert after.verified_candidate_hash == ""


def test_changed_review_artifact_blocks_delivery(tmp_path: Path) -> None:
    from aea.snapshot import capture_snapshot

    _init_repo(tmp_path)
    run_id, rdir = _setup_standard_to_implement(tmp_path)
    st_cur = load_run(tmp_path, run_id)
    cand = capture_snapshot(
        Path(st_cur.worktree_path),
        base_sha=st_cur.base_sha,
        repo_identity=st_cur.repo_identity,
    ).candidate_hash
    vj = _write_verify_json(rdir, ["AC-1", "AC-2"], candidate_hash=cand)
    submit_stage(tmp_path, run_id, Stage.VERIFY, artifact_path=vj)

    review_md = rdir / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )

    # Tamper review.md after REVIEW approval
    review_md.write_text("REJECTED\n", encoding="utf-8")
    with pytest.raises(ValueError, match="artifact.*modified|invalidated"):
        deliver_run(tmp_path, run_id)

    after = load_run(tmp_path, run_id)
    assert after.status == RunStatus.BLOCKED
    assert after.current_stage == Stage.REVIEW
    assert after.review_verdict is None
    assert after.review_record == {}
    assert "review" not in after.completed_stages
