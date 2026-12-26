"""Dynamic, risk- and variant-aware Android verification plan generator."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.intelligence.conventions import LayeredConventionsReport, discover_layered_conventions
from aea.intelligence.graph import ModuleGraphReport, ModuleInfo, discover_module_graph
from aea.intelligence.impact import ImpactReport


@dataclass(frozen=True)
class PlannedTask:
    """A single planned verification task with rationale, command, timeout, and expected reports."""

    task: str
    module: str
    category: str  # compile | unit_test | lint | static_analysis | format | device_test | extra
    required: bool
    rationale: str
    command: list[str]
    timeout_seconds: int
    expected_reports: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class VerificationPlan:
    """Complete verification plan for a candidate or project."""

    project_root: str
    candidate_hash: str
    scope: str
    risk_level: str
    target_variants: list[str] = field(default_factory=list)
    tasks: list[PlannedTask] = field(default_factory=list)
    exemptions: list[str] = field(default_factory=list)
    missing_or_unsupported: list[str] = field(default_factory=list)
    blocked: bool = False
    block_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": self.project_root,
            "candidate_hash": self.candidate_hash,
            "scope": self.scope,
            "risk_level": self.risk_level,
            "target_variants": self.target_variants,
            "tasks": [t.to_dict() for t in self.tasks],
            "exemptions": self.exemptions,
            "missing_or_unsupported": self.missing_or_unsupported,
            "blocked": self.blocked,
            "block_reason": self.block_reason,
        }


_SUPPORTED_KINDS = {"android_app", "android_lib", "android_test", "jvm_lib"}


def _shorten(items: list[str], limit: int = 10) -> str:
    more = f" and {len(items) - limit} more" if len(items) > limit else ""
    return ", ".join(items[:limit]) + more


def _qualify(mod_path: str, task_name: str) -> str:
    if mod_path == ":":
        return task_name
    return f"{mod_path}:{task_name}"


def _cap(s: str) -> str:
    return s[0].upper() + s[1:] if s else s


def _has_device_tests(module_dir: Path) -> bool:
    return any(
        path.suffix in (".kt", ".java")
        for folder in module_dir.glob("src/androidTest*")
        for path in folder.rglob("*")
    )


def _select_variants_for_module(
    mod: ModuleInfo,
    requested_variants: list[str] | None,
) -> tuple[list[str], list[str]]:
    """Return (selected_variants, missing_variants)."""
    # Only variants Gradle can build: a project may disable some of them.
    variants = [v for v in mod.variants if f"assemble{_cap(v)}" in mod.tasks]
    if not variants:
        return [], []
    if requested_variants:
        selected = [v for v in requested_variants if v in variants]
        missing = [v for v in requested_variants if v not in variants]
        return selected, missing
    # Default: pick debug variants (e.g. "debug" or "*Debug")
    debug_vars = [v for v in variants if v == "debug" or v.endswith("Debug")]
    if debug_vars:
        return [debug_vars[0]], []
    return [variants[0]], []


def build_verification_plan(
    project_root: Path,
    impact: ImpactReport | None = None,
    graph: ModuleGraphReport | None = None,
    conventions: LayeredConventionsReport | None = None,
    target_variants: list[str] | None = None,
    exemptions: list[str] | None = None,
    risk_level: str = "standard",
    preferred_variants: tuple[str, ...] = (),
    extra_tasks: tuple[str, ...] = (),
    with_device: bool = False,
) -> VerificationPlan:
    """Build a dynamic, variant- and module-aware verification plan.

    `target_variants` must exist in every module; `preferred_variants` are used where they exist.
    """
    root = project_root.resolve()
    if graph is None:
        graph = discover_module_graph(root)
    if conventions is None:
        conventions = discover_layered_conventions(root)

    exemption_list = sorted(set(exemptions or []))
    candidate_hash = impact.candidate_hash if impact else ""
    scope = impact.scope if impact else "full_project"

    if impact and impact.scope == "none":
        return VerificationPlan(
            project_root=str(root),
            candidate_hash=candidate_hash,
            scope="none",
            risk_level=risk_level,
            target_variants=list(target_variants or []),
            tasks=[],
            exemptions=exemption_list,
        )

    if impact and impact.all_affected_modules:
        target_mod_paths = set(impact.all_affected_modules)
    else:
        target_mod_paths = {m.path for m in graph.modules}

    target_modules = [m for m in graph.modules if m.path in target_mod_paths]
    tasks: list[PlannedTask] = []
    missing_or_unsupported: list[str] = []
    chosen_variants: set[str] = set()

    if graph.incomplete and not target_modules:
        msg = (
            "Incomplete module discovery (static_fallback) resolved 0 modules; "
            "approve/run Gradle to resolve dynamic includes."
        )
        if msg not in exemption_list:
            missing_or_unsupported.append(msg)

    if graph.undiscovered_dirs:
        # These may be affected or depend on what changed; there is no way to tell.
        msg = (
            f"{len(graph.undiscovered_dirs)} module director(ies) could not be identified: "
            f"{_shorten(graph.undiscovered_dirs)}."
        )
        missing_or_unsupported.append(msg)

    if graph.discovery_mode == "gradle_live":
        # A project without anything to compile or test, such as a BOM or a container.
        target_modules = [
            m
            for m in target_modules
            if m.kind != "unknown"
            or not m.tasks
            or any(t == "test" or t.startswith("compile") for t in m.tasks)
        ]

    unidentified = [
        m.path
        for m in target_modules
        if (m.kind not in _SUPPORTED_KINDS or not m.tasks) and m.path not in exemption_list
    ]
    if unidentified:
        missing_or_unsupported.append(
            f"{len(unidentified)} module(s) have an unknown or unsupported type: "
            f"{_shorten(unidentified)}."
        )
    if missing_or_unsupported and graph.live_query_error:
        missing_or_unsupported.append(graph.live_query_error)

    known_variants = {v for m in graph.modules for v in m.variants}
    for name in preferred_variants:
        if name not in known_variants:
            missing_or_unsupported.append(f"No module has the configured variant '{name}'.")

    timeout_base = 900 if risk_level == "complex" else 600

    for mod in target_modules:
        mod_dir = "." if mod.directory == "." else mod.directory
        prefix = "" if mod_dir == "." else f"{mod_dir}/"

        if mod.kind == "android_test" and graph.discovery_mode != "gradle_live":
            # Benchmark modules usually disable their standard variants, so a guess would fail.
            if mod.path not in exemption_list:
                missing_or_unsupported.append(
                    f"The variants of test module {mod.path} are only known to Gradle."
                )
        elif mod.kind in ("android_app", "android_lib", "android_test"):
            # A test module follows the variants of the app it tests, not the requested ones.
            wanted = None if mod.kind == "android_test" else target_variants
            if wanted is None and mod.kind != "android_test":
                wanted = [v for v in preferred_variants if v in mod.variants] or None
            selected_vars, missing_vars = _select_variants_for_module(mod, wanted)
            if not selected_vars and not missing_vars and mod.path not in exemption_list:
                missing_or_unsupported.append(f"Module {mod.path} has no variant to build.")
            for mv in missing_vars:
                msg = f"Requested variant '{mv}' not found on module {mod.path}"
                if mv not in exemption_list:
                    missing_or_unsupported.append(msg)

            for var in selected_vars:
                chosen_variants.add(var)
                cvar = _cap(var)

                compile_task = _qualify(mod.path, f"assemble{cvar}")
                tasks.append(
                    PlannedTask(
                        task=compile_task,
                        module=mod.path,
                        category="compile",
                        required=True,
                        rationale=f"Compile {mod.path} ({var}) in {scope} verification scope.",
                        command=["./gradlew", compile_task, "--no-daemon"],
                        timeout_seconds=timeout_base,
                        expected_reports=[f"{prefix}build/outputs/"],
                    )
                )

                if f"test{cvar}UnitTest" in mod.tasks:
                    unit_task = _qualify(mod.path, f"test{cvar}UnitTest")
                    tasks.append(
                        PlannedTask(
                            task=unit_task,
                            module=mod.path,
                            category="unit_test",
                            required=True,
                            rationale=f"Run JVM unit tests for {mod.path} ({var}).",
                            command=["./gradlew", unit_task, "--no-daemon"],
                            timeout_seconds=timeout_base,
                            expected_reports=[f"{prefix}build/test-results/test{cvar}UnitTest/"],
                        )
                    )

                if with_device and mod.kind != "android_test" and _has_device_tests(root / mod_dir):
                    name = f"connected{cvar}AndroidTest"
                    if graph.discovery_mode == "gradle_live" and name not in mod.tasks:
                        missing_or_unsupported.append(
                            f"Module {mod.path} has device tests, but not for variant {var}."
                        )
                    else:
                        device_task = _qualify(mod.path, name)
                        results = f"{prefix}build/outputs/androidTest-results/connected/"
                        tasks.append(
                            PlannedTask(
                                task=device_task,
                                module=mod.path,
                                category="device_test",
                                required=True,
                                rationale=f"Run device tests for {mod.path} ({var}).",
                                command=["./gradlew", device_task, "--no-daemon"],
                                timeout_seconds=1800,
                                expected_reports=[results],
                            )
                        )

                if mod.kind == "android_test" or f"lint{cvar}" not in mod.tasks:
                    continue
                lint_task = _qualify(mod.path, f"lint{cvar}")
                tasks.append(
                    PlannedTask(
                        task=lint_task,
                        module=mod.path,
                        category="lint",
                        required=(lint_task not in exemption_list),
                        rationale=f"Run Android Lint on {mod.path} ({var}).",
                        command=["./gradlew", lint_task, "--no-daemon"],
                        timeout_seconds=timeout_base,
                        expected_reports=[f"{prefix}build/reports/lint-results-{var}.xml"],
                    )
                )

        elif mod.kind == "jvm_lib":
            compile_name = (
                "compileJava"
                if mod.tasks and "compileKotlin" not in mod.tasks and "compileJava" in mod.tasks
                else "compileKotlin"
            )
            compile_task = _qualify(mod.path, compile_name)
            tasks.append(
                PlannedTask(
                    task=compile_task,
                    module=mod.path,
                    category="compile",
                    required=True,
                    rationale=f"Compile Kotlin/JVM module {mod.path}.",
                    command=["./gradlew", compile_task, "--no-daemon"],
                    timeout_seconds=timeout_base,
                    expected_reports=[f"{prefix}build/classes/"],
                )
            )
            test_task = _qualify(mod.path, "test")
            tasks.append(
                PlannedTask(
                    task=test_task,
                    module=mod.path,
                    category="unit_test",
                    required=True,
                    rationale=f"Run unit tests for JVM module {mod.path}.",
                    command=["./gradlew", test_task, "--no-daemon"],
                    timeout_seconds=timeout_base,
                    expected_reports=[f"{prefix}build/test-results/test/"],
                )
            )

    # Configured static analysis / formatting tasks from conventions
    conv_paths = {e.path for e in conventions.entries}
    if any(p.endswith("detekt.yml") for p in conv_paths):
        tasks.append(
            PlannedTask(
                task="detekt",
                module=":",
                category="static_analysis",
                required=("detekt" not in exemption_list),
                rationale="detekt.yml configuration discovered in repository conventions.",
                command=["./gradlew", "detekt", "--no-daemon"],
                timeout_seconds=300,
                expected_reports=["build/reports/detekt/detekt.xml"],
            )
        )
    if any(p.endswith(("spotless.gradle", "spotless.gradle.kts")) for p in conv_paths):
        tasks.append(
            PlannedTask(
                task="spotlessCheck",
                module=":",
                category="format",
                required=("spotlessCheck" not in exemption_list),
                rationale="Spotless configuration discovered in repository conventions.",
                command=["./gradlew", "spotlessCheck", "--no-daemon"],
                timeout_seconds=300,
                expected_reports=[],
            )
        )
    elif any(p.endswith(".ktlint") for p in conv_paths):
        tasks.append(
            PlannedTask(
                task="ktlintCheck",
                module=":",
                category="format",
                required=("ktlintCheck" not in exemption_list),
                rationale=".ktlint configuration discovered in repository conventions.",
                command=["./gradlew", "ktlintCheck", "--no-daemon"],
                timeout_seconds=300,
                expected_reports=["build/reports/ktlint/"],
            )
        )

    for name in extra_tasks:
        tasks.append(
            PlannedTask(
                task=name,
                module=":",
                category="extra",
                required=True,
                rationale="Listed as an extra task in .aea/config.toml.",
                command=["./gradlew", name, "--no-daemon"],
                timeout_seconds=timeout_base,
            )
        )

    for reason in graph.unsupported_reasons:
        affected = any(reason.startswith(f"Module {m.path} ") for m in target_modules)
        if affected and reason not in exemption_list:
            missing_or_unsupported.append(reason)

    blocked = len(missing_or_unsupported) > 0
    block_reason = "; ".join(missing_or_unsupported) if blocked else None

    return VerificationPlan(
        project_root=str(root),
        candidate_hash=candidate_hash,
        scope=scope,
        risk_level=risk_level,
        target_variants=sorted(chosen_variants),
        tasks=tasks,
        exemptions=exemption_list,
        missing_or_unsupported=missing_or_unsupported,
        blocked=blocked,
        block_reason=block_reason,
    )
