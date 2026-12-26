"""Regression tests for dynamic planner-wired Gradle verification (#45)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aea.gates.gradle_gate import run_gradle_gate
from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import start_run, submit_stage


def _init_git(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_flavored_project_selects_flavor_tasks_not_hardcoded_debug(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        """
plugins { id("com.android.application") }
android {
    flavorDimensions += "tier"
    productFlavors {
        create("free") { dimension = "tier" }
        create("pro") { dimension = "tier" }
    }
}
""",
        encoding="utf-8",
    )
    gw = tmp_path / "gradlew"
    gw.write_text(
        """#!/usr/bin/env bash
echo "$@" >> executed_tasks.log
mkdir -p app/build/outputs
mkdir -p app/build/test-results/testFreeDebugUnitTest
cat > app/build/test-results/testFreeDebugUnitTest/TEST-Free.xml <<'EOF'
<testsuite tests="1" failures="0" errors="0" skipped="0"/>
EOF
mkdir -p app/build/reports
cat > app/build/reports/lint-results-freeDebug.xml <<'EOF'
<issues/>
EOF
exit 0
""",
        encoding="utf-8",
    )
    gw.chmod(0o755)

    res = run_gradle_gate(tmp_path)
    assert res.passed, res.summary
    log = (tmp_path / "executed_tasks.log").read_text(encoding="utf-8")
    assert ":app:assembleFreeDebug" in log
    assert ":app:testFreeDebugUnitTest" in log
    assert ":app:lintFreeDebug" in log
    assert "assembleDebug" not in log


def test_unknown_module_type_blocks_gradle_gate(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text('include(":feature")\n', encoding="utf-8")
    (tmp_path / "feature").mkdir()
    (tmp_path / "feature" / "build.gradle.kts").write_text(
        'plugins { id("custom.unknown.convention") }\n',
        encoding="utf-8",
    )
    gw = tmp_path / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)

    res = run_gradle_gate(tmp_path)
    assert not res.passed
    assert res.status == "incomplete"
    assert ":feature" in res.summary


@pytest.mark.skipif(not shutil.which("gradle"), reason="System gradle not installed")
def test_real_gradle_failing_jvm_test_blocks_and_passing_passes(tmp_path: Path) -> None:
    # Real multi-module Gradle build with :core:data (java-library + JUnit 5)
    (tmp_path / "settings.gradle.kts").write_text(
        'rootProject.name = "RealJvm"\ninclude(":core:data")\n',
        encoding="utf-8",
    )
    (tmp_path / "core" / "data" / "src" / "main" / "java" / "com" / "ex").mkdir(parents=True)
    (tmp_path / "core" / "data" / "src" / "test" / "java" / "com" / "ex").mkdir(parents=True)
    (tmp_path / "core" / "data" / "build.gradle.kts").write_text(
        """
plugins { `java-library` }
repositories { mavenCentral() }
dependencies {
    testImplementation("org.junit.jupiter:junit-jupiter:5.11.4")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}
tasks.test { useJUnitPlatform() }
""",
        encoding="utf-8",
    )
    (tmp_path / "core" / "data" / "src" / "main" / "java" / "com" / "ex" / "Calc.java").write_text(
        "package com.ex;\n"
        "public class Calc { public static int add(int a, int b) { return a + b; } }\n",
        encoding="utf-8",
    )
    test_java = (
        tmp_path / "core" / "data" / "src" / "test" / "java" / "com" / "ex" / "CalcTest.java"
    )
    test_java.write_text(
        "package com.ex;\n"
        "import org.junit.jupiter.api.Test;\n"
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
        "public class CalcTest { @Test void adds() { assertEquals(4, Calc.add(2, 2)); } }\n",
        encoding="utf-8",
    )

    (tmp_path / ".gitignore").write_text(".gradle/\n**/build/\nbuild/\n", encoding="utf-8")
    gradle_bin = shutil.which("gradle")
    gw = tmp_path / "gradlew"
    gw.write_text(f'#!/bin/sh\nexec "{gradle_bin}" "$@"\n', encoding="utf-8")
    gw.chmod(0o755)
    _init_git(tmp_path)

    # Start workflow run and introduce a real failing test in :core:data
    state = start_run("Break test", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    wt_test = wt / "core" / "data" / "src" / "test" / "java" / "com" / "ex" / "CalcTest.java"
    wt_test.write_text(
        "package com.ex;\n"
        "import org.junit.jupiter.api.Test;\n"
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
        "public class CalcTest { @Test void adds() { assertEquals(999, Calc.add(2, 2)); } }\n",
        encoding="utf-8",
    )
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    st_fail, res_fail = submit_stage(tmp_path, state.run_id, Stage.VERIFY)
    assert st_fail.status == RunStatus.BLOCKED
    by_gate = {r.gate: r for r in res_fail}
    assert by_gate["gradle"].passed is False

    # Fix the test in the same worktree -> real Gradle test passes!
    wt_test.write_text(
        "package com.ex;\n"
        "import org.junit.jupiter.api.Test;\n"
        "import static org.junit.jupiter.api.Assertions.assertEquals;\n"
        "public class CalcTest { @Test void adds() { assertEquals(4, Calc.add(2, 2)); } }\n",
        encoding="utf-8",
    )
    # Re-open/re-submit from IMPLEMENT or verify directly
    res_ok = run_gradle_gate(wt)
    assert res_ok.passed is True
    assert res_ok.status == "passed"
