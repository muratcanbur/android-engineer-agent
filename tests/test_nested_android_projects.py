"""Regression tests for nested Android project subdirectories and dirty baseline handling (#49)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import deliver_run, run_dir_for, start_run, submit_stage


def _init_nested_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".gradle/\n**/build/\nbuild/\n", encoding="utf-8")
    (repo / "android" / "app" / "src" / "main" / "kotlin").mkdir(parents=True)
    (repo / "android" / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
    (repo / "android" / "app" / "build.gradle.kts").write_text(
        'plugins { id("com.android.application") }\n', encoding="utf-8"
    )
    (repo / "android" / "app" / "src" / "main" / "kotlin" / "App.kt").write_text(
        "fun app() {}\n", encoding="utf-8"
    )
    gw = repo / "android" / "gradlew"
    gw.write_text(
        """#!/usr/bin/env bash
mkdir -p app/build/outputs app/build/test-results/testDebugUnitTest app/build/reports
cat > app/build/test-results/testDebugUnitTest/TEST-App.xml <<'EOF'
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
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_nested_android_project_subpath_persists_and_delivers(tmp_path: Path) -> None:
    _init_nested_repo(tmp_path)
    state = start_run(
        "Nested feature",
        repo_path=tmp_path,
        size=TaskSize.TRIVIAL,
        project_subpath="android",
    )
    assert state.project_subpath == "android"

    wt = Path(state.worktree_path)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "android" / "app" / "src" / "main" / "kotlin" / "App.kt").write_text(
        "fun app() { println(1) }\n", encoding="utf-8"
    )
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    st_ver, res_ver = submit_stage(tmp_path, state.run_id, Stage.VERIFY)
    assert st_ver.status == RunStatus.IN_PROGRESS, [r.summary for r in res_ver]
    assert st_ver.current_stage == Stage.REVIEW

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    delivered = deliver_run(tmp_path, state.run_id)
    assert delivered.status == RunStatus.COMPLETED


def test_escaping_project_subpath_is_rejected(tmp_path: Path) -> None:
    _init_nested_repo(tmp_path)
    outside = tmp_path.parent / "outside_android"
    outside.mkdir(exist_ok=True)
    (tmp_path / "escape_link").symlink_to(outside)

    for bad in ("../outside", "/etc", "escape_link", "nonexistent"):
        with pytest.raises((ValueError, RuntimeError)):
            start_run("Bad subpath", repo_path=tmp_path, project_subpath=bad)


def test_dirty_baseline_requires_explicit_decision_and_preserves_isolation(
    tmp_path: Path,
) -> None:
    _init_nested_repo(tmp_path)
    (tmp_path / "android" / "app" / "src" / "main" / "kotlin" / "Dirty.kt").write_text(
        "fun dirty() = 1\n", encoding="utf-8"
    )

    # Default (fail) rejects dirty repository without silent drop
    with pytest.raises(RuntimeError, match="uncommitted|dirty"):
        start_run("Dirty default", repo_path=tmp_path, project_subpath="android")

    # Explicit 'ignore' warns and creates clean isolated worktree
    st_ign = start_run(
        "Dirty ignore",
        repo_path=tmp_path,
        project_subpath="android",
        on_dirty_baseline="ignore",
    )
    assert any("dirty" in w.lower() or "uncommitted" in w.lower() for w in st_ign.baseline_warnings)
    wt_ign = Path(st_ign.worktree_path)
    assert not (wt_ign / "android" / "app" / "src" / "main" / "kotlin" / "Dirty.kt").exists()

    # Explicit 'carry_over' warns and brings dirty changes into isolated worktree
    st_carry = start_run(
        "Dirty carry",
        repo_path=tmp_path,
        project_subpath="android",
        on_dirty_baseline="carry_over",
    )
    assert any("dirty" in w.lower() or "carry" in w.lower() for w in st_carry.baseline_warnings)
    wt_carry = Path(st_carry.worktree_path)
    assert (wt_carry / "android" / "app" / "src" / "main" / "kotlin" / "Dirty.kt").exists()
    # Original repo still has its dirty file untouched
    assert (tmp_path / "android" / "app" / "src" / "main" / "kotlin" / "Dirty.kt").exists()
