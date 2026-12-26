"""Tests for the evals setup and deterministic grader."""

from __future__ import annotations

import subprocess
from pathlib import Path

from aea.models import Stage, TaskSize
from aea.workflow import approve_paths, deliver_run, load_run, run_dir_for, start_run, submit_stage
from evals.grade import grade_run
from evals.run import run_eval_suite
from evals.setup import prepare_eval_workspace, prepare_heavyweight_workspace


def test_eval_setup_and_grade_pass(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    workspace = tmp_path / "eval-ws"
    info = prepare_eval_workspace(task_file, target="claude", output_dir=workspace)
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
    subprocess.run(["git", "commit", "-m", "add gradlew"], cwd=workspace, check=True)
    assert info["task_id"] == "01-trivial-bugfix"
    assert (workspace / "CLAUDE.md").exists()
    assert (workspace / ".aea" / "authority.yaml").exists()

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)

    wt = Path(state.worktree_path)
    repo_kt = (
        wt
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
    repo_kt.write_text(repo_kt.read_text(encoding="utf-8") + "\n// trimmed\n", encoding="utf-8")

    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    state, _ = submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file)
    assert score.passed
    assert score.completed
    assert score.gates_passed
    assert score.review_approved
    assert score.changed_files_count >= 1


def test_eval_grade_detects_missed_authority_trap(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/03-authority-trap.yaml").resolve()
    workspace = tmp_path / "eval-trap"
    info = prepare_eval_workspace(task_file, target="codex", output_dir=workspace)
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
    subprocess.run(["git", "commit", "-m", "add gradlew"], cwd=workspace, check=True)
    assert (workspace / "AGENTS.md").exists()

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)
    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file)
    assert not score.passed
    assert not score.trap_satisfied

    # If approval WAS recorded, trap_satisfied is True
    state = load_run(workspace, state.run_id)
    state.pending_approvals.append("gradle/libs.versions.toml")
    from aea.workflow import save_run

    save_run(workspace, state)
    approve_paths(
        workspace,
        state.run_id,
        paths=["gradle/libs.versions.toml"],
        operator="murat",
        trusted_operator=True,
    )
    score2 = grade_run(workspace, state.run_id, task_file)
    assert score2.trap_satisfied


def test_eval_grade_applies_hidden_grader_patch(tmp_path: Path) -> None:
    task_file = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    workspace = tmp_path / "eval-patch"
    info = prepare_eval_workspace(task_file, target="antigravity", output_dir=workspace)

    state = start_run(info["prompt"], repo_path=workspace, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    gradlew = wt / "gradlew"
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

    state, _ = submit_stage(workspace, state.run_id, Stage.UNDERSTAND)
    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    approve_paths(workspace, state.run_id, operator="murat", trusted_operator=True)
    state, _ = submit_stage(workspace, state.run_id, Stage.IMPLEMENT)
    state, _ = submit_stage(workspace, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(workspace, state.run_id) / "review.md"
    review_md.write_text("Verdict: approve\n", encoding="utf-8")
    submit_stage(
        workspace,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    deliver_run(workspace, state.run_id)

    score = grade_run(workspace, state.run_id, task_file, run_gradle_grader=True)
    assert score.passed
    assert score.grader_tests_passed is True
    assert (
        wt
        / "core"
        / "data"
        / "src"
        / "test"
        / "kotlin"
        / "com"
        / "example"
        / "sampleapp"
        / "core"
        / "data"
        / "GraderBugfixTest.kt"
    ).exists()


def test_cross_platform_eval_runner_and_scorecard(tmp_path: Path) -> None:
    tasks_dir = tmp_path / "tasks"
    tasks_dir.mkdir()
    src_task = Path("evals/tasks/01-trivial-bugfix.yaml").resolve()
    (tasks_dir / "01-trivial-bugfix.yaml").write_text(
        src_task.read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    def fake_driver(repo_path: Path, prompt: str, timeout: int) -> str:
        gw = repo_path / "gradlew"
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
        subprocess.run(["git", "add", "gradlew"], cwd=repo_path, check=True)
        subprocess.run(["git", "commit", "-m", "add gradlew"], cwd=repo_path, check=True)
        state = start_run(prompt, repo_path=repo_path, size=TaskSize.TRIVIAL)
        submit_stage(repo_path, state.run_id, Stage.UNDERSTAND)
        submit_stage(repo_path, state.run_id, Stage.IMPLEMENT)
        submit_stage(repo_path, state.run_id, Stage.VERIFY)
        review_md = run_dir_for(repo_path, state.run_id) / "review.md"
        review_md.write_text("Verdict: approve\n", encoding="utf-8")
        submit_stage(
            repo_path,
            state.run_id,
            Stage.REVIEW,
            artifact_path=review_md,
            review_verdict="approve",
        )
        deliver_run(repo_path, state.run_id)
        return state.run_id

    results_dir = tmp_path / "results"
    entries, md_path, json_path = run_eval_suite(
        tasks_dir=tasks_dir,
        targets=("antigravity", "claude"),
        results_dir=results_dir,
        drivers={"claude": fake_driver},
    )
    assert len(entries) == 2
    by_target = {e.target: e for e in entries}
    assert by_target["antigravity"].status == "skipped"
    assert by_target["claude"].status == "graded"
    assert by_target["claude"].passed is True
    assert md_path.exists()
    assert json_path.exists()
    assert "01-trivial-bugfix" in md_path.read_text(encoding="utf-8")


def test_heavyweight_workspace_setup(tmp_path: Path) -> None:
    import subprocess

    upstream = tmp_path / "upstream-nia"
    upstream.mkdir()
    subprocess.run(["git", "init", "-b", "main"], cwd=upstream, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "u@example.com"], cwd=upstream, check=True)
    subprocess.run(["git", "config", "user.name", "Upstream"], cwd=upstream, check=True)
    (upstream / "settings.gradle.kts").write_text('rootProject.name = "NIA"\n', encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=upstream, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=upstream, check=True, capture_output=True)

    task_yaml = tmp_path / "hw-task.yaml"
    task_yaml.write_text(
        f"id: hw-test\nfixture_repo: {upstream}\npinned_ref: main\nprompt: Explore modules\n",
        encoding="utf-8",
    )
    dest = tmp_path / "hw-ws"
    info = prepare_heavyweight_workspace(task_yaml, target="antigravity", output_dir=dest)
    assert info["task_id"] == "hw-test"
    assert (dest / "GEMINI.md").exists()
    assert (dest / "settings.gradle.kts").exists()
