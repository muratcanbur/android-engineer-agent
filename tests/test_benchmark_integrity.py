"""Regression tests for benchmark fixtures, hidden checks, grader, and A/B analyzer (#57)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from aea.models import Stage, TaskSize
from aea.workflow import deliver_run, run_dir_for, start_run, submit_stage
from evals.ab_runner import ABExperimentReport, ABRunConfig, PairedRunRecord, run_ab_evaluation
from evals.analyze import EvaluationThresholds, analyze_ab_report
from evals.grade import grade_run
from evals.setup import prepare_eval_workspace


def test_grade_run_blocks_when_hidden_check_or_gradlew_missing(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    workspace = tmp_path / "ws"
    info = prepare_eval_workspace(task_file, target="claude", output_dir=workspace)
    # Create a minimal fake gradlew just to pass verify stage, then remove it before grading
    gw = workspace / "gradlew"
    gw.write_text(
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
    gw.chmod(0o755)
    subprocess.run(["git", "add", "gradlew"], cwd=workspace, check=True)
    subprocess.run(["git", "commit", "-m", "add gw"], cwd=workspace, check=True)

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    submit_stage(workspace, state.run_id, Stage.UNDERSTAND)
    submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    submit_stage(workspace, state.run_id, Stage.VERIFY)
    rev = run_dir_for(workspace, state.run_id) / "review.md"
    rev.write_text("Verdict: approve\n", encoding="utf-8")
    submit_stage(workspace, state.run_id, Stage.REVIEW, artifact_path=rev, review_verdict="approve")
    deliver_run(workspace, state.run_id)

    # Remove gradlew in worktree so hidden grader cannot execute
    (Path(state.worktree_path) / "gradlew").unlink()

    score = grade_run(workspace, state.run_id, task_file, run_gradle_grader=True)
    assert score.passed is False
    assert score.grader_tests_passed is False


def test_analyzer_never_returns_go_when_aea_worse_than_baseline() -> None:
    records = []
    for i in range(5):
        records.append(
            PairedRunRecord(
                task_id=f"t-{i}",
                arm="baseline",
                repeat_index=0,
                order_index=i * 2,
                status="completed",
                task_success=True,  # 100% baseline
                regressions=0,
                first_pass_acceptance=True,
                token_consumption=1000,
                execution_time_seconds=10.0,
                human_interventions=0,
                estimated_cost_usd=0.05,
            )
        )
        records.append(
            PairedRunRecord(
                task_id=f"t-{i}",
                arm="aea",
                repeat_index=0,
                order_index=i * 2 + 1,
                status="completed",
                task_success=(i < 4),  # 80% AEA (worse than 100% baseline!)
                regressions=0,
                first_pass_acceptance=(i < 4),
                token_consumption=2000,
                execution_time_seconds=20.0,
                human_interventions=0,
                estimated_cost_usd=0.10,
            )
        )

    report = ABExperimentReport(
        generated_at="2026-12-26T00:00:00Z",
        config=ABRunConfig(model="test", runtime="codex", base_revision="abc"),
        records=records,
    )
    analysis = analyze_ab_report(
        report,
        task_categories={f"t-{i}": "bug_fix" for i in range(5)},
        thresholds=EvaluationThresholds(
            min_completed_pairs=5,
            min_aea_pass_rate=0.75,
            max_regression_rate=0.10,
            min_first_pass_rate=0.70,
        ),
    )
    assert analysis.decision == "NO_GO"


def test_ab_runner_without_driver_raises_clear_error_when_paid_allowed() -> None:
    with pytest.raises(RuntimeError, match="driver"):
        run_ab_evaluation(
            tasks=[{"id": "01-trivial-bugfix"}],
            config=ABRunConfig(
                model="test",
                runtime="codex",
                base_revision="abc",
                allow_paid_api=True,
            ),
            driver=None,
        )


def test_benchmark_manifest_and_heavyweight_pins_are_valid() -> None:
    manifest = yaml.safe_load(Path("evals/benchmark/manifest.yaml").read_text(encoding="utf-8"))
    assert len(manifest["tasks"]) >= 5
    for t in manifest["tasks"]:
        patch_path = Path("evals/benchmark") / t["hidden_regression_check"]
        assert patch_path.is_file(), f"Missing hidden check: {patch_path}"

    nia = yaml.safe_load(Path("evals/heavyweight/nowinandroid.yaml").read_text(encoding="utf-8"))
    ref = str(nia["pinned_ref"])
    assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref)


def test_real_sample_app_fixture_builds_and_hidden_check_discriminates(tmp_path: Path) -> None:
    import shutil

    gradle_bin = shutil.which("gradle")
    if not gradle_bin:
        pytest.skip("gradle not installed in environment")

    fixture_src = Path("evals/fixtures/sample-app").resolve()
    ws = tmp_path / "sample-app"
    shutil.copytree(fixture_src, ws)
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)

    # Apply hidden check 01-trivial-bugfix.patch onto unfixed fixture -> MUST FAIL
    patch_file = Path("evals/tasks/01-trivial-bugfix.patch").resolve()
    subprocess.run(["git", "apply", str(patch_file)], cwd=ws, check=True)
    fail_proc = subprocess.run(
        [gradle_bin, ":core:data:test", "--no-daemon"],
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert fail_proc.returncode != 0

    # Fix the bug in FakeGreetingRepository.kt -> MUST PASS
    repo_kt = (
        ws
        / "core"
        / "data"
        / "src"
        / "main"
        / "kotlin"
        / "com"
        / "example"
        / "sampleapp"
        / "core"
        / "data"
        / "GreetingRepository.kt"
    )
    repo_kt.write_text(
        repo_kt.read_text(encoding="utf-8").replace(
            "nameFlow.value = name",
            'nameFlow.value = name.trim().ifBlank { "Android" }',
        ),
        encoding="utf-8",
    )
    pass_proc = subprocess.run(
        [gradle_bin, ":core:data:test", "--no-daemon"],
        cwd=ws,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert pass_proc.returncode == 0, pass_proc.stdout + pass_proc.stderr

