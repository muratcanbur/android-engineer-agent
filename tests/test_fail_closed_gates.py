"""Regression tests for fail-closed verification gates and typed spec evidence (#14)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from aea.gates.gradle_gate import run_gradle_gate
from aea.gates.spec_gate import run_spec_gate
from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import run_dir_for, start_run, submit_stage


def _init_repo(repo: Path, with_gradlew: bool = True) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("# App\n", encoding="utf-8")
    if with_gradlew:
        gw = repo / "gradlew"
        gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_standard_run_blocks_missing_wrapper_and_invalid_evidence(tmp_path: Path) -> None:
    _init_repo(tmp_path, with_gradlew=False)
    state = start_run("Feature", repo_path=tmp_path, size=TaskSize.STANDARD)
    rdir = run_dir_for(tmp_path, state.run_id)

    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    exp = rdir / "explore.md"
    exp.write_text("# Explore\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.EXPLORE, artifact_path=exp)

    spec = rdir / "spec.md"
    spec.write_text("- AC-1: Feature works\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.SPEC, artifact_path=spec)

    des = rdir / "design.md"
    des.write_text("# Design\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.DESIGN, artifact_path=des)
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)

    # Arbitrary string evidence in verify.json + missing gradlew -> both fail closed!
    ver = rdir / "verify.json"
    ver.write_text(json.dumps({"criteria_evidence": {"AC-1": "trust me"}}), encoding="utf-8")
    st, results = submit_stage(tmp_path, state.run_id, Stage.VERIFY, artifact_path=ver)
    assert st.status == RunStatus.BLOCKED
    by_gate = {r.gate: r for r in results}
    assert by_gate["gradle"].status == "unavailable"
    assert by_gate["gradle"].passed is False
    assert by_gate["spec"].passed is False


def test_spec_gate_rejects_duplicate_ac_and_missing_required_spec(tmp_path: Path) -> None:
    missing = run_spec_gate(tmp_path, require_spec=True)
    assert not missing.passed

    rdir = tmp_path / "run"
    rdir.mkdir()
    (rdir / "spec.md").write_text("- AC-1: First\n- AC-1: Duplicate\n", encoding="utf-8")
    dup = run_spec_gate(tmp_path, run_dir=rdir, require_spec=True)
    assert not dup.passed
    assert "Duplicate" in dup.summary


def test_gradle_gate_blocks_on_failing_command(tmp_path: Path) -> None:
    gw = tmp_path / "gradlew"
    gw.write_text("#!/bin/sh\necho 'compile error' >&2\nexit 1\n", encoding="utf-8")
    gw.chmod(0o755)
    res = run_gradle_gate(tmp_path)
    assert not res.passed
    assert res.status == "failed"


def test_untracked_weakened_test_blocks_implement(tmp_path: Path) -> None:
    _init_repo(tmp_path, with_gradlew=True)
    state = start_run("Add test", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    test_file = wt / "src" / "test" / "WeakTest.kt"
    test_file.parent.mkdir(parents=True, exist_ok=True)
    test_file.write_text("@Ignore\nfun skipped() {}\n", encoding="utf-8")

    st, results = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert st.status == RunStatus.BLOCKED
    by_gate = {r.gate: r for r in results}
    assert by_gate["conventions"].passed is False


def _gradle_project(root: Path, console: str) -> Path:
    (root / "settings.gradle.kts").write_text(
        'include(":app", ":core:data", ":tools")\n', encoding="utf-8"
    )
    for module, source_set in (("app", "test"), ("core/data", "test"), ("tools", "testFixtures")):
        sources = root / module / "src" / source_set / "kotlin"
        sources.mkdir(parents=True)
        (sources / "SomeTest.kt").write_text("class SomeTest\n", encoding="utf-8")
        (root / module / "build.gradle.kts").write_text("plugins { }\n", encoding="utf-8")
    gw = root / "gradlew"
    gw.write_text(f"#!/bin/sh\ncat <<'EOF'\n{console}\nEOF\n", encoding="utf-8")
    gw.chmod(0o755)
    return root


def test_gradle_gate_is_unverified_when_a_module_was_not_tested(tmp_path: Path) -> None:
    console = (
        "> Task :app:testDebugUnitTest UP-TO-DATE\n"
        "> Task :core:data:compileTestKotlin\n"
        "> Task :core:data:test NO-SOURCE"
    )
    res = run_gradle_gate(_gradle_project(tmp_path, console))
    assert (res.passed, res.status) == (False, "unverified")
    assert res.evidence["tested_modules"] == [":app"]
    assert res.evidence["untested_modules"] == [":core:data"]


def test_gradle_gate_passes_when_every_tested_module_ran(tmp_path: Path) -> None:
    console = "> Task :app:testFreeDebugUnitTest\n> Task :core:data:test FROM-CACHE"
    res = run_gradle_gate(_gradle_project(tmp_path, console))
    assert (res.passed, res.status) == (True, "passed")


def test_gradle_gate_ignores_tests_of_separate_builds(tmp_path: Path) -> None:
    root = _gradle_project(tmp_path, "> Task :app:test\n> Task :core:data:test")
    nested = root / "samples" / "demo"
    (nested / "src" / "test").mkdir(parents=True)
    (nested / "src" / "test" / "DemoTest.kt").write_text("class DemoTest\n", encoding="utf-8")
    (nested / "settings.gradle").write_text("", encoding="utf-8")
    assert run_gradle_gate(root).passed
