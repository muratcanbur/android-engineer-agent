"""Gradle and optional adb instrumented test gate (fail-closed when required)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from aea.gates.authority_gate import run_authority_gate
from aea.gates.security_gate import run_security_gate
from aea.intelligence.graph import discover_module_graph
from aea.intelligence.impact import analyze_change_impact
from aea.models import Finding, GateResult
from aea.paths import is_within_root, normalize_rel_path
from aea.snapshot import ChangeSnapshot
from aea.verification.evidence import execute_planned_tasks, redact_secrets
from aea.verification.planner import build_verification_plan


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
    approvals: list[str] | None = None,
    snapshot: ChangeSnapshot | None = None,
    trusted_repo_path: Path | None = None,
    target_variants: list[str] | None = None,
    project_subpath: str = "",
) -> GateResult:
    """Run ./gradlew verification tasks in the worktree (fails closed if wrapper missing)."""
    gradle_root = worktree_path
    if project_subpath and project_subpath != ".":
        try:
            norm_sub = normalize_rel_path(project_subpath)
        except ValueError as exc:
            return GateResult(
                gate="gradle",
                passed=False,
                status="blocked",
                summary=f"Invalid project_subpath: {exc}",
                findings=[Finding(severity="error", message=str(exc), rule="gradle.bad_subpath")],
            )
        gradle_root = worktree_path / norm_sub
        if not is_within_root(gradle_root, worktree_path) or not gradle_root.is_dir():
            return GateResult(
                gate="gradle",
                passed=False,
                status="blocked",
                summary=f"Project subpath '{project_subpath}' is outside worktree or missing.",
                findings=[
                    Finding(
                        severity="error",
                        message="Invalid nested Android project subpath.",
                        rule="gradle.bad_subpath",
                    )
                ],
            )

    gradlew = gradle_root / "gradlew"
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

    if not is_within_root(gradlew, gradle_root):
        return GateResult(
            gate="gradle",
            passed=False,
            status="blocked",
            summary="Gradle wrapper resolves outside worktree; execution blocked.",
            findings=[
                Finding(
                    severity="error",
                    message="Unsafe ./gradlew symlink outside worktree.",
                    rule="gradle.unsafe_wrapper",
                )
            ],
            evidence={"blocked_by_safety_gate": True},
        )

    git_check = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=worktree_path,
        capture_output=True,
        text=True,
        check=False,
    )
    if git_check.returncode == 0:
        auth_res = run_authority_gate(
            worktree_path,
            approvals=approvals,
            snapshot=snapshot,
            trusted_repo_path=trusted_repo_path,
        )
        sec_res = run_security_gate(worktree_path, snapshot=snapshot)
        if not auth_res.passed or not sec_res.passed:
            reasons = [r.summary for r in (auth_res, sec_res) if not r.passed]
            return GateResult(
                gate="gradle",
                passed=False,
                status="blocked",
                summary="Gradle execution blocked by safety gate: " + "; ".join(reasons),
                findings=[
                    Finding(
                        severity="error",
                        message="; ".join(reasons),
                        rule="gradle.safety_gate_blocked",
                    )
                ],
                evidence={"blocked_by_safety_gate": True},
            )

    if tasks is None:
        graph = discover_module_graph(
            gradle_root,
            query_gradle=True,
            approvals=approvals,
            trusted_repo_path=trusted_repo_path,
        )
        has_settings = any(
            (gradle_root / name).exists()
            for name in ("settings.gradle.kts", "settings.gradle")
        )
        if graph.modules or has_settings:
            impact = None
            if snapshot is not None:
                if gradle_root == worktree_path:
                    impact = analyze_change_impact(snapshot, graph=graph)
                else:
                    sub_prefix = normalize_rel_path(project_subpath).rstrip("/") + "/"
                    sub_changed = tuple(
                        p[len(sub_prefix) :]
                        for p in snapshot.changed_files
                        if p.startswith(sub_prefix)
                    )
                    if sub_changed:
                        sub_snap = ChangeSnapshot(
                            base_sha=snapshot.base_sha,
                            repo_identity=snapshot.repo_identity,
                            worktree_path=str(gradle_root),
                            changed_files=sub_changed,
                            deleted_files=tuple(
                                p[len(sub_prefix) :]
                                for p in snapshot.deleted_files
                                if p.startswith(sub_prefix)
                            ),
                            renamed_files=(),
                            untracked_files=(),
                            diff_text="",
                            tree_sha=snapshot.tree_sha,
                            candidate_hash=snapshot.candidate_hash,
                        )
                        impact = analyze_change_impact(sub_snap, graph=graph)
            plan = build_verification_plan(
                gradle_root,
                impact=impact,
                graph=graph,
                target_variants=target_variants,
            )
            if plan.blocked:
                return GateResult(
                    gate="gradle",
                    passed=False,
                    status="incomplete",
                    summary=f"Cannot plan a complete verification: {plan.block_reason}",
                    findings=[
                        Finding(
                            severity="error",
                            message=plan.block_reason or "Verification plan blocked.",
                            rule="gradle.plan_incomplete",
                        )
                    ],
                    evidence={
                        "missing_or_unsupported": plan.missing_or_unsupported,
                        "discovery_mode": graph.discovery_mode,
                        "candidate_hash": snapshot.candidate_hash if snapshot else None,
                    },
                )
            if not plan.tasks:
                return GateResult(
                    gate="gradle",
                    passed=True,
                    status="passed",
                    summary=f"No Gradle tasks required (scope={plan.scope}).",
                    evidence={
                        "tasks": [],
                        "scope": plan.scope,
                        "discovery_mode": graph.discovery_mode,
                        "candidate_hash": snapshot.candidate_hash if snapshot else None,
                    },
                )

            cand_hash = snapshot.candidate_hash if snapshot else ""
            evidences = execute_planned_tasks(gradle_root, plan.tasks, candidate_hash=cand_hash)
            task_names = [pt.task for pt in plan.tasks]
            failed_evs = [
                (pt, ev)
                for pt, ev in zip(plan.tasks, evidences, strict=True)
                if pt.required and ev.status not in ("passed", "no_tests")
            ]
            if failed_evs:
                findings = [
                    Finding(
                        severity="error",
                        message=(
                            f"Task {pt.task} {ev.status} (exit={ev.exit_code}): "
                            f"{ev.output_tail[-500:]}"
                        ),
                        rule="gradle.task_failure",
                    )
                    for pt, ev in failed_evs
                ]
                return GateResult(
                    gate="gradle",
                    passed=False,
                    status="failed",
                    summary=(
                        "Gradle verification failed for task(s): "
                        + ", ".join(pt.task for pt, _ in failed_evs)
                    ),
                    findings=findings,
                    evidence={
                        "tasks": task_names,
                        "task_evidences": [ev.to_dict() for ev in evidences],
                        "discovery_mode": graph.discovery_mode,
                        "candidate_hash": cand_hash or None,
                    },
                )

            tested = {
                pt.module
                for pt, ev in zip(plan.tasks, evidences, strict=True)
                if pt.category == "unit_test" and ev.status == "passed"
            }
            planned_modules = {pt.module for pt in plan.tasks}
            untested = sorted(
                m.path
                for m in graph.modules
                if m.path in planned_modules - tested and m.kind != "android_test"
            )
            summary = f"Gradle passed ({len(task_names)} planned task(s)): " + ", ".join(task_names)
            if untested:
                summary += f". No unit tests in: {', '.join(untested)}"
            return GateResult(
                gate="gradle",
                passed=True,
                status="passed",
                summary=summary,
                evidence={
                    "untested_modules": untested,
                    "tasks": task_names,
                    "task_evidences": [ev.to_dict() for ev in evidences],
                    "discovery_mode": graph.discovery_mode,
                    "candidate_hash": cand_hash or None,
                },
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
            cwd=gradle_root,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except OSError as exc:
        err_msg = redact_secrets(str(exc))
        return GateResult(
            gate="gradle",
            passed=False,
            status="unavailable",
            summary=f"Failed to execute ./gradlew: {err_msg}",
            findings=[Finding(severity="error", message=err_msg, rule="gradle.exec_error")],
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
        tail = redact_secrets("\n".join((res.stdout + "\n" + res.stderr).splitlines()[-40:]))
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
