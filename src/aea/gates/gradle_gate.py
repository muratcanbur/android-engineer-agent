"""Gradle and optional adb instrumented test gate (fail-closed when required)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from aea.intelligence.graph import discover_module_graph
from aea.models import Finding, GateResult


def _has_connected_device() -> bool:
    if not shutil.which("adb"):
        return False
    res = subprocess.run(["adb", "devices"], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return False
    lines = [ln.strip() for ln in res.stdout.splitlines()[1:] if ln.strip()]
    return any(ln.endswith("\tdevice") or " device" in ln for ln in lines)


# e.g. "> Task :core:data:test UP-TO-DATE"; the root project prints "> Task :test".
_TASK_LINE_RE = re.compile(
    r"^> Task (?P<module>(?::[^:\s]+)*):(?P<task>[^:\s]+)(?: (?P<outcome>[A-Z-]+))?\s*$",
    re.MULTILINE,
)
_UNIT_TEST_TASK_RE = re.compile(r"^(?:test|test\w*UnitTest|jvmTest|allTests)$")
_NOT_RUN = {"NO-SOURCE", "SKIPPED", "FAILED"}
_SETTINGS_FILES = ("settings.gradle.kts", "settings.gradle")


def _modules_with_unit_tests(root: Path) -> list[str]:
    """Gradle paths of modules in this build that contain JVM unit test sources."""
    paths_by_dir = {m.directory: m.path for m in discover_module_graph(root).modules}
    modules: set[str] = set()
    for current, dirs, files in os.walk(root):
        here = Path(current)
        if here != root and any(name in files for name in _SETTINGS_FILES):
            dirs[:] = []  # a separate Gradle build
            continue
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("build", "buildSrc")]
        if here.name != "src":
            continue
        test_sets = [d for d in dirs if re.match(r"(?:test(?!Fixtures)(?:[A-Z]|$)|jvmTest$)", d)]
        dirs[:] = []
        if any(f.suffix in (".kt", ".java") for d in test_sets for f in (here / d).rglob("*")):
            directory = here.parent.relative_to(root).as_posix()
            default = ":" if directory == "." else ":" + directory.replace("/", ":")
            modules.add(paths_by_dir.get(directory, default))
    return sorted(modules)


def _unit_test_coverage(root: Path, gradle_output: str) -> tuple[list[str], list[str]]:
    """Split modules that have unit tests into (tested, untested) using Gradle's own task log."""
    ran = {
        m["module"] or ":"
        for m in _TASK_LINE_RE.finditer(gradle_output)
        if _UNIT_TEST_TASK_RE.match(m["task"]) and m["outcome"] not in _NOT_RUN
    }
    expected = _modules_with_unit_tests(root)
    return [m for m in expected if m in ran], [m for m in expected if m not in ran]


def run_gradle_gate(
    worktree_path: Path,
    tasks: list[str] | None = None,
    with_device: bool = False,
    timeout_seconds: int = 600,
    allow_missing_wrapper: bool = False,
) -> GateResult:
    """Run ./gradlew verification tasks in the worktree (fails closed if wrapper missing)."""
    gradlew = worktree_path / "gradlew"
    if not gradlew.exists():
        if allow_missing_wrapper:
            return GateResult(
                gate="gradle",
                passed=True,
                status="not_applicable",
                summary="No ./gradlew found; explicitly exempted.",
                evidence={"gradlew_present": False, "exempted": True},
            )
        return GateResult(
            gate="gradle",
            passed=False,
            status="unavailable",
            summary="No ./gradlew found in worktree; required Gradle verification unavailable.",
            findings=[
                Finding(
                    severity="error",
                    message="Missing ./gradlew wrapper; cannot run Gradle verification.",
                    rule="gradle.missing_wrapper",
                )
            ],
            evidence={"gradlew_present": False},
        )

    selected_tasks = list(tasks or ["assembleDebug", "testDebugUnitTest", "lintDebug"])
    if (
        (with_device or _has_connected_device())
        and "connectedDebugAndroidTest" not in selected_tasks
    ):
        selected_tasks.append("connectedDebugAndroidTest")

    cmd = [str(gradlew), *selected_tasks, "--no-daemon", "--console=plain"]
    try:
        res = subprocess.run(
            cmd,
            cwd=worktree_path,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except OSError as exc:
        return GateResult(
            gate="gradle",
            passed=False,
            status="unavailable",
            summary=f"Failed to execute ./gradlew: {exc}",
            findings=[Finding(severity="error", message=str(exc), rule="gradle.exec_error")],
            evidence={"tasks": selected_tasks},
        )
    except subprocess.TimeoutExpired:
        return GateResult(
            gate="gradle",
            passed=False,
            status="failed",
            summary=f"Gradle timed out after {timeout_seconds}s running {selected_tasks}.",
            findings=[
                Finding(
                    severity="error",
                    message="Gradle execution timed out",
                    rule="gradle.timeout",
                )
            ],
            evidence={"tasks": selected_tasks},
        )

    if res.returncode != 0:
        tail = "\n".join((res.stdout + "\n" + res.stderr).splitlines()[-40:])
        return GateResult(
            gate="gradle",
            passed=False,
            status="failed",
            summary=f"Gradle failed (exit {res.returncode}) for tasks: {', '.join(selected_tasks)}",
            findings=[Finding(severity="error", message=tail, rule="gradle.task_failure")],
            evidence={"tasks": selected_tasks, "returncode": res.returncode},
        )

    tested, untested = _unit_test_coverage(worktree_path, res.stdout)
    evidence = {
        "tasks": selected_tasks,
        "returncode": 0,
        "tested_modules": tested,
        "untested_modules": untested,
    }
    if untested:
        return GateResult(
            gate="gradle",
            passed=False,
            status="unverified",
            summary=(
                f"Gradle succeeded, but the unit tests of {len(untested)} module(s) did not run: "
                f"{', '.join(untested)}"
            ),
            findings=[
                Finding(
                    severity="error",
                    message=f"Module {mod} has unit tests that no executed Gradle task ran.",
                    rule="gradle.untested_module",
                )
                for mod in untested
            ],
            evidence=evidence,
        )
    return GateResult(
        gate="gradle",
        passed=True,
        status="passed",
        summary=(
            f"Gradle passed: {', '.join(selected_tasks)} "
            + (f"(unit tests ran in {', '.join(tested)})" if tested else "(no unit tests found)")
        ),
        evidence=evidence,
    )
