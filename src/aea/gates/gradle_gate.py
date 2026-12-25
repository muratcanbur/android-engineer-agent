"""Gradle and optional adb instrumented test gate (fail-closed when required)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from aea.models import Finding, GateResult


def _has_connected_device() -> bool:
    if not shutil.which("adb"):
        return False
    res = subprocess.run(["adb", "devices"], capture_output=True, text=True, check=False)
    if res.returncode != 0:
        return False
    lines = [ln.strip() for ln in res.stdout.splitlines()[1:] if ln.strip()]
    return any(ln.endswith("\tdevice") or " device" in ln for ln in lines)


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

    cmd = [str(gradlew), *selected_tasks, "--no-daemon"]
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

    return GateResult(
        gate="gradle",
        passed=True,
        status="passed",
        summary=f"Gradle passed: {', '.join(selected_tasks)}",
        evidence={"tasks": selected_tasks, "returncode": 0},
    )
