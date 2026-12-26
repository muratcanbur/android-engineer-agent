"""Gradle and optional adb instrumented test gate (fail-closed when required)."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path

from aea.config import ConfigError, ProjectConfig, load_config
from aea.gates.authority_gate import run_authority_gate
from aea.gates.security_gate import run_security_gate
from aea.intelligence.graph import discover_module_graph
from aea.intelligence.impact import analyze_change_impact, is_docs_only
from aea.models import Finding, GateResult
from aea.paths import is_within_root, normalize_rel_path
from aea.snapshot import ChangeSnapshot, SnapshotError, resolve_git_identity
from aea.verification.device import discover_devices, select_device
from aea.verification.evidence import execute_planned_tasks, redact_secrets
from aea.verification.planner import build_verification_plan


def _in_subproject(snapshot: ChangeSnapshot, root: Path, prefix: str) -> ChangeSnapshot | None:
    """Narrow a snapshot to the files below prefix, or return None if there are none."""

    def inside(paths: Iterable[str]) -> tuple[str, ...]:
        return tuple(p[len(prefix) :] for p in paths if p.startswith(prefix))

    # The old location of a moved file counts as a deletion there.
    moved = inside(old for old, _ in snapshot.renamed_files)
    changed = tuple(sorted({*inside(snapshot.changed_files), *moved}))
    if not changed:
        return None
    return replace(
        snapshot,
        worktree_path=str(root),
        changed_files=changed,
        deleted_files=tuple(sorted({*inside(snapshot.deleted_files), *moved})),
        renamed_files=(),
        untracked_files=(),
        diff_text="",
        added_lines={},
    )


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
    config = ProjectConfig()
    try:
        commit = snapshot.base_sha if snapshot else resolve_git_identity(worktree_path)[0]
        config = load_config(worktree_path, commit)
    except SnapshotError:
        pass  # Not a git repository, or no commit yet: there is no config to read.
    except ConfigError as exc:
        return GateResult(
            gate="gradle",
            passed=False,
            status="blocked",
            summary=str(exc),
            findings=[Finding(severity="error", message=str(exc), rule="gradle.bad_config")],
        )
    project_subpath = project_subpath or config.project_path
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

    if tasks is None and snapshot is not None and is_docs_only(snapshot):
        return GateResult(
            gate="gradle",
            passed=True,
            status="passed",
            summary="No Gradle tasks required: only documentation changed.",
            evidence={
                "tasks": [],
                "scope": "none",
                "affected_modules": [],
                "candidate_hash": snapshot.candidate_hash,
            },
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
                scoped: ChangeSnapshot | None = snapshot
                if gradle_root != worktree_path:
                    prefix = normalize_rel_path(project_subpath).rstrip("/") + "/"
                    scoped = _in_subproject(snapshot, gradle_root, prefix)
                if scoped is not None:
                    impact = analyze_change_impact(scoped, graph=graph)
            plan = build_verification_plan(
                gradle_root,
                impact=impact,
                graph=graph,
                target_variants=target_variants,
                preferred_variants=config.variants,
                extra_tasks=config.extra_tasks,
                with_device=with_device,
            )
            scope_evidence = {
                "scope": plan.scope,
                "affected_modules": impact.all_affected_modules
                if impact
                else [m.path for m in graph.modules],
                "scope_reasons": impact.escalation_reasons if impact else [],
                "discovery_mode": graph.discovery_mode,
                "candidate_hash": snapshot.candidate_hash if snapshot else None,
            }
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
                        **scope_evidence,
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
                        **scope_evidence,
                    },
                )

            env: dict[str, str] = {}
            if any(pt.category == "device_test" for pt in plan.tasks):
                device, reason = select_device(discover_devices(), os.environ.get("ANDROID_SERIAL"))
                if device is None:
                    message = f"Device tests were requested. {reason}"
                    return GateResult(
                        gate="gradle",
                        passed=False,
                        status="incomplete",
                        summary=message,
                        findings=[
                            Finding(severity="error", message=message, rule="gradle.no_device")
                        ],
                        evidence=scope_evidence,
                    )
                env["ANDROID_SERIAL"] = device.serial
                scope_evidence["device"] = device.to_dict()

            cand_hash = snapshot.candidate_hash if snapshot else ""
            evidences = execute_planned_tasks(
                gradle_root,
                plan.tasks,
                candidate_hash=cand_hash,
                timeout_seconds=config.timeout_minutes and config.timeout_minutes * 60,
                env=env,
            )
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
                        **scope_evidence,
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
            if with_device and not env:
                summary += ". The affected modules have no device tests"
            return GateResult(
                gate="gradle",
                passed=True,
                status="passed",
                summary=summary,
                evidence={
                    "untested_modules": untested,
                    "tasks": task_names,
                    "task_evidences": [ev.to_dict() for ev in evidences],
                    **scope_evidence,
                },
            )

    selected_tasks = list(tasks or ["assembleDebug", "testDebugUnitTest", "lintDebug"])
    if with_device and "connectedDebugAndroidTest" not in selected_tasks:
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
