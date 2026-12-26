"""End-to-end supervised pilot readiness verification on sample-app fixture (#30)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from aea.intelligence import discover_module_graph, discover_project_profile
from aea.models import Stage, TaskSize
from aea.verification import build_verification_plan
from aea.workflow import build_review_packet, deliver_run, start_run, submit_stage

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_supervised_pilot_end_to_end_on_sample_app(tmp_path: Path) -> None:
    repo = tmp_path / "pilot-sample-app"
    shutil.copytree(SAMPLE_APP, repo)
    gradlew = repo / "gradlew"
    gradlew.write_text(
        """#!/usr/bin/env bash
mkdir -p app/build/outputs app/build/test-results/testDebugUnitTest app/build/reports
mkdir -p core/data/build/classes core/data/build/test-results/test
cat > app/build/test-results/testDebugUnitTest/TEST-App.xml <<'EOF'
<testsuite tests="1" failures="0" errors="0" skipped="0"/>
EOF
cat > core/data/build/test-results/test/TEST-Core.xml <<'EOF'
<testsuite tests="1" failures="0" errors="0" skipped="0"/>
EOF
cat > app/build/reports/lint-results-debug.xml <<'EOF'
<issues/>
EOF
exit 0
""",
        encoding="utf-8",
    )
    gradlew.chmod(0o755)

    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "pilot@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Pilot Operator"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "baseline"], cwd=repo, check=True, capture_output=True
    )

    profile = discover_project_profile(repo)
    graph = discover_module_graph(repo)
    plan = build_verification_plan(repo, graph=graph)
    assert profile.is_android_project is True
    assert not plan.blocked

    state = start_run("Pilot bounded task", repo_path=repo, size=TaskSize.TRIVIAL)
    u_art = tmp_path / "understand.md"
    u_art.write_text("# Understand\nBounded pilot change.\n", encoding="utf-8")
    state, _ = submit_stage(repo, state.run_id, Stage.UNDERSTAND, artifact_path=u_art)

    wt = Path(state.worktree_path)
    target = wt / "app" / "src" / "main" / "kotlin" / "PilotNote.kt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("fun pilotNote(): String = \"ready\"\n", encoding="utf-8")

    state, imp_res = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    assert all(r.passed for r in imp_res)

    state, ver_res = submit_stage(repo, state.run_id, Stage.VERIFY)
    assert all(r.passed for r in ver_res)

    packet = build_review_packet(repo, state.run_id)
    assert packet["candidate_hash"]

    r_art = tmp_path / "review.md"
    r_art.write_text("# Pilot Review\nNo critical findings.\n", encoding="utf-8")
    state, _ = submit_stage(
        repo, state.run_id, Stage.REVIEW, artifact_path=r_art, review_verdict="approve"
    )
    delivered = deliver_run(repo, state.run_id)
    assert delivered.status.value == "completed"
