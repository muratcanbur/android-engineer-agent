"""The Gradle gate must neither fail ordinary projects nor pass without evidence."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from aea.gates.gradle_gate import run_gradle_gate
from aea.gradle_output import failure_reason, parse_task_outcomes
from aea.intelligence.graph import ModuleGraphReport, ModuleInfo, discover_module_graph
from aea.intelligence.impact import ImpactReport
from aea.verification.evidence import execute_planned_tasks
from aea.verification.planner import PlannedTask, build_verification_plan

REPORT = "lib/build/test-results/test/TEST-A.xml"
PASSING = '<testsuite tests="1" failures="0" errors="0" skipped="0"/>'
FAILING = '<testsuite tests="2" failures="1" errors="0" skipped="0"/>'


def fake_gradle(root: Path, body: str) -> None:
    gradlew = root / "gradlew"
    gradlew.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    gradlew.chmod(0o755)


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def old_report(root: Path) -> None:
    os.utime(write(root / REPORT, PASSING), (1, 1))


def planned(task: str, category: str, reports: list[str], required: bool = True) -> PlannedTask:
    return PlannedTask(task, ":lib", category, required, "", ["./gradlew", task], 30, reports)


UNIT = planned(":lib:test", "unit_test", ["lib/build/test-results/test/"])
LINT = planned(":lib:lintDebug", "lint", ["lib/build/reports/lint-results-debug.xml"])
COMPILE = planned(":lib:compileKotlin", "compile", [])


def statuses(root: Path, *tasks: PlannedTask) -> list[str]:
    return [e.status for e in execute_planned_tasks(root, list(tasks), "c")]


def test_all_tasks_run_in_one_gradle_call(tmp_path: Path) -> None:
    fake_gradle(tmp_path, f"echo \"$@\" >> calls\nmkdir -p $(dirname {REPORT})\n"
                f"echo '{PASSING}' > {REPORT}")
    assert statuses(tmp_path, COMPILE, UNIT) == ["passed", "passed"]
    calls = (tmp_path / "calls").read_text(encoding="utf-8").splitlines()
    assert len(calls) == 1
    assert calls[0].startswith(":lib:compileKotlin :lib:test --continue")


def test_module_without_tests_passes_but_hidden_tests_do_not(tmp_path: Path) -> None:
    fake_gradle(tmp_path, 'echo "> Task :lib:test NO-SOURCE"')
    assert statuses(tmp_path, UNIT) == ["no_tests"]
    write(tmp_path / "lib/src/test/kotlin/ATest.kt", "class ATest { @Test fun a() {} }\n")
    assert statuses(tmp_path, UNIT) == ["failed"]


@pytest.mark.parametrize("label", ["UP-TO-DATE", "FROM-CACHE"])
def test_reused_reports_count_only_if_gradle_says_so(tmp_path: Path, label: str) -> None:
    old_report(tmp_path)
    fake_gradle(tmp_path, f'echo "> Task :lib:test {label}"')
    assert statuses(tmp_path, UNIT) == ["passed"]
    write(tmp_path / REPORT, FAILING)
    assert statuses(tmp_path, UNIT) == ["failed"]

    old_report(tmp_path)
    fake_gradle(tmp_path, 'echo "> Task :lib:test"')
    assert statuses(tmp_path, UNIT) == ["failed"]
    # Text printed by the build itself cannot turn an executed task into a reused one.
    fake_gradle(tmp_path, f'echo "> Task :lib:test"; echo "> Task :lib:test {label}"')
    assert statuses(tmp_path, UNIT) == ["failed"]


def test_lint_report_is_judged_by_the_task_that_writes_it(tmp_path: Path) -> None:
    os.utime(write(tmp_path / LINT.expected_reports[0], "<issues/>"), (1, 1))
    fake_gradle(
        tmp_path, 'echo "> Task :lib:lintReportDebug UP-TO-DATE"; echo "> Task :lib:lintDebug"'
    )
    assert statuses(tmp_path, LINT) == ["passed"]
    fake_gradle(tmp_path, 'echo "> Task :lib:lintReportDebug"; echo "> Task :lib:lintDebug"')
    assert statuses(tmp_path, LINT) == ["failed"]


def test_failures_are_attributed_to_the_right_task(tmp_path: Path) -> None:
    other = planned(":other:compileKotlin", "compile", [])
    fake_gradle(
        tmp_path,
        'echo "> Task :lib:compileKotlin"\necho "> Task :lib:test FAILED"\n'
        f"mkdir -p $(dirname {REPORT})\necho '{FAILING}' > {REPORT}\n"
        'echo "* What went wrong:"\necho "Tests failed."\nexit 1',
    )
    results = execute_planned_tasks(tmp_path, [COMPILE, UNIT, other], "c")
    assert [e.status for e in results] == ["passed", "failed", "failed"]
    assert "1 of 2 test(s) failed" in results[1].output_tail
    assert "did not run this task" in results[2].output_tail


def test_build_that_fails_outside_the_planned_tasks_does_not_pass(tmp_path: Path) -> None:
    fake_gradle(
        tmp_path, 'echo "> Task :lib:compileKotlin"; echo "> Task :lib:coverage FAILED"; exit 1'
    )
    assert statuses(tmp_path, COMPILE) == ["failed"]


def test_optional_task_cannot_stop_the_required_ones(tmp_path: Path) -> None:
    fake_gradle(tmp_path, 'case "$*" in *detekt*) exit 1;; esac')
    detekt = planned("detekt", "static_analysis", [], required=False)
    assert statuses(tmp_path, COMPILE, detekt) == ["passed", "failed"]


def test_gradle_output_parsing() -> None:
    output = "> Task :a:x\n> Task :a:x FAILED\n> Task :a:x UP-TO-DATE\n text > Task :b:y\n"
    assert parse_task_outcomes(output) == {":a:x": "FAILED"}
    log = "noise\n* What went wrong:\nNo SDK.\n> Set it.\n\n* Try:\n> x\n"
    assert failure_reason(log) == "No SDK. > Set it."


LIVE_PAYLOAD = [
    {
        "path": ":app",
        "directory": "app",
        "kind": "android_app",
        "build_types": ["debug", "release"],
        "flavors": {"tier": ["free", "pro"]},
        "tasks": [
            "assembleProDebug",
            "compileProDebugJavaWithJavac",
            "compileProDebugUnitTestJavaWithJavac",
            "lintProDebug",
            "testProDebugUnitTest",
        ],
    },
    {
        "path": ":bench",
        "directory": "tools/bench",
        "kind": "android_test",
        "build_types": ["benchmark", "debug"],
        "tasks": ["assembleBenchmark", "compileBenchmarkJavaWithJavac", "lintBenchmark"],
    },
    {"path": ":bom", "directory": "bom", "kind": "unknown", "tasks": ["assemble", "check"]},
]


def live_project(root: Path, payload: list[dict]) -> None:
    write(root / "settings.gradle.kts", 'include(":app", ":bench", ":bom")\n')
    for directory in ("app", "tools/bench", "bom", "kmp"):
        write(root / directory / "build.gradle.kts", "")
    write(root / "payload.json", json.dumps(payload))
    # Like Gradle with a configuration cache: the init script is skipped unless it is off.
    fake_gradle(
        root,
        'case "$*" in *configuration-cache=false*) echo __AEA_GRAPH_START__; cat payload.json; '
        "echo; echo __AEA_GRAPH_END__;; esac",
    )


def test_live_query_plans_only_what_gradle_can_build(tmp_path: Path) -> None:
    live_project(tmp_path, LIVE_PAYLOAD)
    graph = discover_module_graph(tmp_path)
    assert graph.discovery_mode == "gradle_live"
    plan = build_verification_plan(tmp_path, graph=graph)
    assert not plan.blocked, plan.block_reason
    assert [t.task for t in plan.tasks] == [
        ":app:assembleProDebug",
        ":app:testProDebugUnitTest",
        ":app:lintProDebug",
        ":bench:assembleBenchmark",
    ]


def test_unsupported_module_with_code_is_named(tmp_path: Path) -> None:
    kmp = {"path": ":kmp", "directory": "kmp", "kind": "unknown", "tasks": ["compileKotlinJvm"]}
    live_project(tmp_path, [*LIVE_PAYLOAD, kmp])
    plan = build_verification_plan(tmp_path, graph=discover_module_graph(tmp_path))
    assert plan.block_reason == "1 module(s) have an unknown or unsupported type: :kmp."


def test_failed_live_query_is_explained(tmp_path: Path) -> None:
    write(tmp_path / "settings.gradle.kts", 'include(":x")\n')
    write(tmp_path / "x" / "build.gradle.kts", 'plugins { id("my.convention") }\n')
    fake_gradle(tmp_path, 'echo "* What went wrong:"; echo "SDK location not found."; exit 1')
    result = run_gradle_gate(tmp_path)
    assert result.status == "incomplete"
    assert ":x" in result.summary
    assert "SDK location not found." in result.summary


def test_computed_includes_report_unidentified_modules(tmp_path: Path) -> None:
    write(tmp_path / "settings.gradle", 'rootDir.eachDir { include ":${it.name}" }\n')
    write(tmp_path / "build.gradle", "apply plugin: 'java'\n")
    write(tmp_path / "feature" / "build.gradle", "")
    write(tmp_path / "sample" / "settings.gradle", "")
    write(tmp_path / "sample" / "build.gradle", "")
    graph = discover_module_graph(tmp_path, query_gradle=False)
    assert graph.undiscovered_dirs == ["feature"]
    plan = build_verification_plan(tmp_path, graph=graph)
    assert plan.blocked
    assert "feature" in (plan.block_reason or "")


def test_unidentified_modules_matter_only_when_affected() -> None:
    java = ModuleInfo(":a", "a", "jvm_lib", tasks=["compileJava", "test"])
    graph = ModuleGraphReport(
        "/x",
        modules=[java, ModuleInfo(":b", "b", "unknown")],
        unsupported_reasons=["Module :b uses native/CMake build (not statically modeled)."],
        incomplete=True,
    )
    impact = ImpactReport("c", "s", "module_scoped", all_affected_modules=[":a"])
    plan = build_verification_plan(Path("/x"), impact=impact, graph=graph)
    assert not plan.blocked
    assert [t.task for t in plan.tasks] == [":a:compileJava", ":a:test"]
    assert build_verification_plan(Path("/x"), graph=graph).blocked


@pytest.mark.skipif(not shutil.which("gradle"), reason="System gradle not installed")
def test_real_gradle_configuration_cache_repeat_runs_and_module_without_tests(
    tmp_path: Path,
) -> None:
    write(tmp_path / "settings.gradle.kts", 'include(":empty", ":lib")\n')
    write(tmp_path / "gradle.properties", "org.gradle.configuration-cache=true\n"
        "org.gradle.unsafe.isolated-projects=true\n")
    write(tmp_path / ".gitignore", ".gradle/\nbuild/\n")
    for name in ("empty", "lib"):
        write(tmp_path / name / "build.gradle.kts", "plugins { `java-library` }\n")
        write(tmp_path / name / "src/main/java/A.java", "public class A {}\n")
    fake_gradle(tmp_path, f'exec "{shutil.which("gradle")}" "$@"')
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    identity = ["-c", "user.name=AEA Test", "-c", "user.email=aea@example.com"]
    subprocess.run(["git", *identity, "commit", "-qm", "init"], cwd=tmp_path, check=True)

    for _ in range(2):
        result = run_gradle_gate(tmp_path)
        assert result.passed, result.summary
        assert result.evidence["discovery_mode"] == "gradle_live"
        assert result.evidence["untested_modules"] == [":empty", ":lib"]
