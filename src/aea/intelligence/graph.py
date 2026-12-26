"""Static, read-only discovery of Gradle module graph, variants, flavors, and build logic."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.gradle_output import failure_reason
from aea.paths import is_within_root

_INCLUDE_CALL_RE = re.compile(r"\binclude\s*\(([^)]*)\)|\binclude\s+([^\n;]+)")
_STRING_LIT_RE = re.compile(r"""["'](:[^"']+|[^"':][^"']*)["']""")
_PROJECT_DEP_RE = re.compile(r"""project\s*\(\s*["'](:[^"']+)["']\s*\)""")
_TYPE_SAFE_DEP_RE = re.compile(r"\bprojects\.([a-zA-Z0-9_.]+)")
_FLAVOR_DIM_RE = re.compile(r"\bflavorDimensions\s*(?:\+=\s*|listOf\(|=\s*| )([^\n]+)")
_BLOCK_NAME_RE = re.compile(
    r"""(?:create\s*\(\s*["']([a-zA-Z0-9_-]+)["']\s*\)"""
    r"""|getByName\s*\(\s*["']([a-zA-Z0-9_-]+)["']\s*\)"""
    r"""|([a-zA-Z0-9_-]+)\s*\{)"""
)
_DIMENSION_ASSIGN_RE = re.compile(r"""dimension\s*(?:=|\s)\s*["']([^"']+)["']""")
_CONVENTION_PLUGIN_RE = re.compile(r"""id\s*\(\s*["']([a-zA-Z0-9_.-]+)["']\s*\)""")


@dataclass
class ModuleInfo:
    """Discovered metadata for a single Gradle module."""

    path: str  # e.g. ":app", ":core:data", ":"
    directory: str  # relative to project root
    kind: str  # "android_app" | "android_lib" | "jvm_lib" | "android_test" | "unknown"
    dependencies: list[str] = field(default_factory=list)
    build_types: list[str] = field(default_factory=list)
    flavors: dict[str, list[str]] = field(default_factory=dict)  # dimension -> [flavor, ...]
    variants: list[str] = field(default_factory=list)
    source_sets: list[str] = field(default_factory=list)
    tasks: list[str] = field(default_factory=list)
    convention_plugins: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ModuleGraphReport:
    """Machine-readable module graph, build logic, and variant/task inventory."""

    project_root: str
    modules: list[ModuleInfo] = field(default_factory=list)
    edges: dict[str, list[str]] = field(default_factory=dict)
    reverse_edges: dict[str, list[str]] = field(default_factory=dict)
    build_logic_dirs: list[str] = field(default_factory=list)
    convention_plugins: list[str] = field(default_factory=list)
    version_catalogs: list[str] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)
    uncertainties: list[str] = field(default_factory=list)
    unsupported_reasons: list[str] = field(default_factory=list)
    discovery_mode: str = "static_fallback"
    incomplete: bool = False
    # Directories with a build file that static discovery could not tie to a module.
    undiscovered_dirs: list[str] = field(default_factory=list)
    live_query_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": self.project_root,
            "modules": [m.to_dict() for m in self.modules],
            "edges": self.edges,
            "reverse_edges": self.reverse_edges,
            "build_logic_dirs": self.build_logic_dirs,
            "convention_plugins": self.convention_plugins,
            "version_catalogs": self.version_catalogs,
            "cycles": self.cycles,
            "uncertainties": self.uncertainties,
            "unsupported_reasons": self.unsupported_reasons,
            "discovery_mode": self.discovery_mode,
            "incomplete": self.incomplete,
            "undiscovered_dirs": self.undiscovered_dirs,
            "live_query_error": self.live_query_error,
        }


_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE = re.compile(r"//[^\n]*")


# Settings that compute their modules instead of listing them.
_DYNAMIC_INCLUDE_RE = re.compile(
    r"forEach|fileTree|walk\(|walkTopDown|eachFile|eachDir|listFiles|\bfor\s*\("
    r"|\binclude\b[^\n]*\$|\bapply\s*\(?\s*from\b"
)
_SETTINGS_NAMES = ("settings.gradle.kts", "settings.gradle")
_BUILD_NAMES = ("build.gradle.kts", "build.gradle")
_NOT_MODULE_DIRS = {"build", "build-logic", "buildSrc", "node_modules", "src"}


def _undiscovered_module_dirs(root: Path, known_dirs: set[str]) -> list[str]:
    """Return directories that look like modules but are not in known_dirs."""
    found: list[str] = []
    for current, dirs, files in os.walk(root):
        here = Path(current)
        if here != root and any(name in files for name in _SETTINGS_NAMES):
            dirs.clear()  # a separate build
            continue
        dirs[:] = sorted(d for d in dirs if d not in _NOT_MODULE_DIRS and not d.startswith("."))
        rel = here.relative_to(root).as_posix()
        if rel != "." and rel not in known_dirs and any(name in files for name in _BUILD_NAMES):
            found.append(rel)
    return found


def _strip_comments(text: str) -> str:
    text = _BLOCK_COMMENT_RE.sub("", text)
    return _LINE_COMMENT_RE.sub("", text)


def _safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _normalize_module_path(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned.startswith(":"):
        cleaned = ":" + cleaned
    return cleaned


def _module_dir(root: Path, mod_path: str) -> Path:
    if mod_path == ":":
        return root
    parts = [p for p in mod_path.split(":") if p]
    return root.joinpath(*parts)


def _discover_included_modules(root: Path, uncertainties: list[str]) -> list[str]:
    for name in ("settings.gradle.kts", "settings.gradle"):
        settings_path = root / name
        if settings_path.exists():
            raw_text = _safe_read(settings_path)
            text = _strip_comments(raw_text)
            if _DYNAMIC_INCLUDE_RE.search(text):
                uncertainties.append(
                    f"Dynamic module inclusion detected in {name}; "
                    "static module list may be incomplete."
                )
            modules: set[str] = set()
            for match in _INCLUDE_CALL_RE.finditer(text):
                arg_text = match.group(1) or match.group(2) or ""
                for lit in _STRING_LIT_RE.findall(arg_text):
                    if lit.startswith("//") or lit.startswith("http") or "$" in lit:
                        continue
                    modules.add(_normalize_module_path(lit))
            if modules:
                return sorted(modules)
            # Single-module root project
            if (root / "build.gradle.kts").exists() or (root / "build.gradle").exists():
                return [":"]
            return []
    if (root / "build.gradle.kts").exists() or (root / "build.gradle").exists():
        return [":"]
    uncertainties.append("No settings.gradle(.kts) or root build.gradle(.kts) found.")
    return []


def _parse_module_kind(build_text: str) -> str:
    lower = build_text.lower()
    if "com.android.application" in lower or "android.application" in lower:
        return "android_app"
    if "com.android.library" in lower or "android.library" in lower:
        return "android_lib"
    if "com.android.test" in lower:
        return "android_test"
    if (
        "org.jetbrains.kotlin.jvm" in lower
        or "kotlin-jvm" in lower
        or "kotlin.jvm" in lower
        or 'id("java-library")' in lower
        or "apply plugin: 'java'" in lower
    ):
        return "jvm_lib"
    return "unknown"


def _parse_dependencies(
    build_text: str,
    known_modules: set[str],
    uncertainties: list[str],
    mod_path: str,
) -> list[str]:
    cleaned = _strip_comments(build_text)
    deps: set[str] = set()
    for m in _PROJECT_DEP_RE.finditer(cleaned):
        deps.add(_normalize_module_path(m.group(1)))
    for m in _TYPE_SAFE_DEP_RE.finditer(cleaned):
        # Convert projects.core.data -> :core:data (or kebab-case)
        parts = m.group(1).split(".")
        candidate = ":" + ":".join(parts)
        if candidate in known_modules:
            deps.add(candidate)
        else:
            # Try camelCase -> kebab-case
            kebab_parts = [re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", p).lower() for p in parts]
            kebab_cand = ":" + ":".join(kebab_parts)
            if kebab_cand in known_modules:
                deps.add(kebab_cand)
            else:
                uncertainties.append(
                    f"Module {mod_path} references type-safe accessor projects.{m.group(1)} "
                    "which could not be resolved to an included module."
                )
    deps.discard(mod_path)
    return sorted(deps)


def _extract_brace_block(text: str, keyword: str) -> str | None:
    """Return the inner text of `<keyword> { ... }` using balanced brace matching."""
    m = re.search(rf"\b{keyword}\s*\{{", text)
    if not m:
        return None
    depth = 1
    idx = m.end()
    while idx < len(text) and depth > 0:
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[m.end() : idx]
        idx += 1
    return None


def _parse_variants(
    kind: str,
    build_text: str,
) -> tuple[list[str], dict[str, list[str]], list[str], list[str]]:
    if kind in ("jvm_lib", "unknown"):
        compile_task = "compileKotlin" if "kotlin" in build_text.lower() else "compileJava"
        tasks = [compile_task, "test"] if kind == "jvm_lib" else []
        return [], {}, [], tasks

    build_types = {"debug", "release"}
    bt_body = _extract_brace_block(build_text, "buildTypes")
    if bt_body is not None:
        for bm in _BLOCK_NAME_RE.finditer(bt_body):
            name = bm.group(1) or bm.group(2) or bm.group(3)
            if name and name not in ("buildTypes", "proguardFiles"):
                build_types.add(name)

    dims: list[str] = []
    dim_match = _FLAVOR_DIM_RE.search(build_text)
    if dim_match:
        dims = [d for d in _STRING_LIT_RE.findall(dim_match.group(1))]

    flavors: dict[str, list[str]] = {}
    pf_body = _extract_brace_block(build_text, "productFlavors")
    if pf_body is not None:
        for fm in _BLOCK_NAME_RE.finditer(pf_body):
            fname = fm.group(1) or fm.group(2) or fm.group(3)
            if not fname or fname in ("productFlavors",):
                continue
            # Look ahead briefly for dimension assignment
            snippet = pf_body[fm.end() : fm.end() + 200]
            dm = _DIMENSION_ASSIGN_RE.search(snippet)
            dim = dm.group(1) if dm else (dims[0] if dims else "default")
            flavors.setdefault(dim, [])
            if fname not in flavors[dim]:
                flavors[dim].append(fname)

    sorted_bt = sorted(build_types)
    sorted_flavors = {k: sorted(v) for k, v in sorted(flavors.items())}

    # Compute Cartesian product of flavor dimensions + buildTypes
    combos: list[str] = [""]
    for dim in sorted(sorted_flavors):
        next_combos: list[str] = []
        for prefix in combos:
            for fl in sorted_flavors[dim]:
                cap_fl = fl if not prefix else fl[0].upper() + fl[1:]
                next_combos.append(f"{prefix}{cap_fl}")
        combos = next_combos

    variants: list[str] = []
    for prefix in combos:
        for bt in sorted_bt:
            cap_bt = bt if not prefix else bt[0].upper() + bt[1:]
            variants.append(f"{prefix}{cap_bt}")

    tasks: list[str] = []
    for var in variants:
        cap_var = var[0].upper() + var[1:]
        tasks.append(f"assemble{cap_var}")
        tasks.append(f"test{cap_var}UnitTest")
        tasks.append(f"lint{cap_var}")

    return sorted_bt, sorted_flavors, variants, tasks


def _detect_cycles(edges: dict[str, list[str]]) -> list[list[str]]:
    visited: set[str] = set()
    stack: list[str] = []
    on_stack: set[str] = set()
    cycles: list[list[str]] = []

    def dfs(node: str) -> None:
        visited.add(node)
        stack.append(node)
        on_stack.add(node)
        for dep in edges.get(node, []):
            if dep not in visited:
                dfs(dep)
            elif dep in on_stack:
                idx = stack.index(dep)
                cycles.append(stack[idx:] + [dep])
        stack.pop()
        on_stack.remove(node)

    for node in sorted(edges):
        if node not in visited:
            dfs(node)
    return cycles


_GRADLE_INIT_SCRIPT = """
gradle.projectsEvaluated {
    if (gradle.parent != null) { return }
    def payload = []
    def rootDirPath = rootProject.projectDir.toPath().toAbsolutePath().normalize()
    rootProject.allprojects.each { p ->
        def pPath = p.projectDir.toPath().toAbsolutePath().normalize()
        def relDir = rootDirPath.relativize(pPath).toString().replace('\\\\', '/')
        if (relDir == '') { relDir = '.' }

        def kind = 'unknown'
        if (p.plugins.hasPlugin('com.android.application')) {
            kind = 'android_app'
        } else if (p.plugins.hasPlugin('com.android.library')) {
            kind = 'android_lib'
        } else if (p.plugins.hasPlugin('com.android.test')) {
            kind = 'android_test'
        } else if (
            p.plugins.hasPlugin('org.jetbrains.kotlin.jvm')
            || p.plugins.hasPlugin('java-library')
            || p.plugins.hasPlugin('java')
        ) {
            kind = 'jvm_lib'
        }

        def deps = new LinkedHashSet<String>()
        p.configurations.each { cfg ->
            cfg.dependencies.withType(org.gradle.api.artifacts.ProjectDependency).each { pd ->
                def dp = pd.hasProperty('dependencyProject') ? pd.dependencyProject.path : pd.path
                if (dp && dp != p.path) { deps.add(dp) }
            }
        }

        def buildTypes = []
        def flavors = [:]
        def androidExt = p.extensions.findByName('android')
        if (androidExt != null) {
            try {
                androidExt.buildTypes.each { bt -> buildTypes.add(bt.name) }
            } catch (Throwable ignored) {}
            try {
                androidExt.productFlavors.each { pf ->
                    def dim = pf.dimension ?: 'default'
                    if (!flavors.containsKey(dim)) { flavors[dim] = [] }
                    flavors[dim].add(pf.name)
                }
            } catch (Throwable ignored) {}
        }

        def taskNames = p.tasks.names.collect { it.toString() }.sort()
        payload.add([
            path: p.path,
            directory: relDir,
            kind: kind,
            dependencies: deps.toList().sort(),
            build_types: buildTypes.sort(),
            flavors: flavors,
            tasks: taskNames,
        ])
    }
    println('__AEA_GRAPH_START__')
    println(groovy.json.JsonOutput.toJson(payload))
    println('__AEA_GRAPH_END__')
}
""".strip()


def _select_gradle_executable(
    root: Path,
    *,
    allow_system_gradle: bool,
    approvals: list[str] | None,
    trusted_repo_path: Path | None,
) -> tuple[str | None, str | None]:
    gradlew = root / "gradlew"
    if gradlew.is_file():
        if not is_within_root(gradlew, root):
            return None, "Gradle wrapper resolves outside project root; live query blocked."
        git_check = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if git_check.returncode == 0:
            from aea.gates.authority_gate import run_authority_gate

            auth_res = run_authority_gate(
                root,
                approvals=approvals,
                trusted_repo_path=trusted_repo_path,
            )
            if not auth_res.passed:
                return (
                    None,
                    f"Gradle wrapper unapproved ({auth_res.summary}); "
                    "falling back to incomplete static discovery.",
                )
        return str(gradlew), None
    if allow_system_gradle:
        sys_gradle = shutil.which("gradle")
        if sys_gradle:
            return sys_gradle, None
    return None, "No ./gradlew wrapper available for live Gradle project query."


def _query_gradle_graph(
    root: Path,
    executable: str,
    timeout_seconds: int = 300,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".gradle",
        prefix="aea-graph-",
        encoding="utf-8",
        delete=True,
    ) as tmp:
        tmp.write(_GRADLE_INIT_SCRIPT)
        tmp.flush()
        try:
            res = subprocess.run(
                [
                    executable,
                    "--init-script",
                    tmp.name,
                    "help",
                    "--no-daemon",
                    "-q",
                    # A configuration cache hit skips the init script, and on-demand
                    # configuration skips modules. Properties, unlike flags, are ignored by
                    # Gradle versions that do not know them.
                    "-Dorg.gradle.configuration-cache=false",
                    "-Dorg.gradle.unsafe.configuration-cache=false",
                    "-Dorg.gradle.configureondemand=false",
                    # Isolated projects need the cache and forbid reading other projects.
                    "-Dorg.gradle.isolated-projects=false",
                    "-Dorg.gradle.unsafe.isolated-projects=false",
                ],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"Live Gradle query failed ({exc}); falling back to static discovery."

    if res.returncode != 0:
        from aea.verification.evidence import redact_secrets

        reason = redact_secrets(failure_reason(res.stdout + "\n" + res.stderr))
        return (
            None,
            f"Live Gradle query exited {res.returncode} ({reason}); "
            "falling back to static discovery.",
        )

    out = res.stdout
    start_marker = "__AEA_GRAPH_START__"
    end_marker = "__AEA_GRAPH_END__"
    if start_marker not in out or end_marker not in out:
        return None, "Live Gradle query produced no graph output; falling back to static discovery."

    raw_json = out.rsplit(start_marker, 1)[1].split(end_marker, 1)[0].strip()
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        return (
            None,
            f"Invalid JSON from live Gradle query ({exc}); falling back to static discovery.",
        )
    if not isinstance(parsed, list):
        return None, "Unexpected Gradle graph payload; falling back to static discovery."
    return parsed, None


_COMPILE_VARIANT_RE = re.compile(r"^compile([A-Z]\w*)JavaWithJavac$")
_TEST_COMPONENTS = ("UnitTest", "AndroidTest", "TestFixtures", "ScreenshotTest")


def _variants_from_tasks(tasks: list[str]) -> list[str]:
    """Return the variants Gradle really has: some combinations may be disabled or reordered."""
    names = [m.group(1) for t in tasks if (m := _COMPILE_VARIANT_RE.match(t))]
    return sorted(n[0].lower() + n[1:] for n in names if not n.endswith(_TEST_COMPONENTS))


def _compute_variants(
    build_types: list[str],
    flavors: dict[str, list[str]],
) -> list[str]:
    if not build_types:
        return []
    combos: list[str] = [""]
    for dim in sorted(flavors):
        next_combos: list[str] = []
        for prefix in combos:
            for fl in sorted(flavors[dim]):
                cap_fl = fl if not prefix else fl[0].upper() + fl[1:]
                next_combos.append(f"{prefix}{cap_fl}")
        combos = next_combos
    variants: list[str] = []
    for prefix in combos:
        for bt in sorted(build_types):
            cap_bt = bt if not prefix else bt[0].upper() + bt[1:]
            variants.append(f"{prefix}{cap_bt}")
    return variants


def discover_module_graph(
    project_root: Path,
    *,
    query_gradle: bool = True,
    allow_system_gradle: bool = False,
    approvals: list[str] | None = None,
    trusted_repo_path: Path | None = None,
) -> ModuleGraphReport:
    """Discover Gradle modules, dependencies, variants, and tasks (live or static fallback)."""
    root = project_root.resolve()
    uncertainties: list[str] = []
    unsupported: list[str] = []
    live_query_error: str | None = None

    build_logic_dirs: list[str] = []
    convention_plugins: set[str] = set()
    for candidate in ("build-logic", "buildSrc"):
        cand_dir = root / candidate
        if cand_dir.is_dir():
            build_logic_dirs.append(candidate)
            for gf in sorted(cand_dir.rglob("*.gradle*")):
                text = _safe_read(gf)
                for m in _CONVENTION_PLUGIN_RE.finditer(text):
                    convention_plugins.add(m.group(1))

    version_catalogs: list[str] = []
    toml_path = root / "gradle" / "libs.versions.toml"
    if toml_path.exists():
        version_catalogs.append("gradle/libs.versions.toml")
        try:
            tomllib.loads(_safe_read(toml_path))
        except tomllib.TOMLDecodeError as exc:
            uncertainties.append(f"Invalid TOML in gradle/libs.versions.toml: {exc}")

    if query_gradle:
        exe, exe_err = _select_gradle_executable(
            root,
            allow_system_gradle=allow_system_gradle,
            approvals=approvals,
            trusted_repo_path=trusted_repo_path,
        )
        if exe_err:
            live_query_error = exe_err
            uncertainties.append(exe_err)
        elif exe is not None:
            live_projects, query_err = _query_gradle_graph(root, exe)
            if query_err:
                live_query_error = query_err
                uncertainties.append(query_err)
            elif live_projects is not None:
                modules: list[ModuleInfo] = []
                edges: dict[str, list[str]] = {}
                reverse_edges: dict[str, list[str]] = {}
                all_paths = {str(p.get("path", ":")) for p in live_projects}
                non_root_exists = any(p != ":" for p in all_paths)
                for entry in live_projects:
                    mod_path = str(entry.get("path", ":"))
                    if non_root_exists and mod_path == ":" and entry.get("kind") == "unknown":
                        continue
                    rel_dir = str(entry.get("directory", "."))
                    mod_dir = root / rel_dir
                    has_build_file = (
                        (mod_dir / "build.gradle.kts").exists()
                        or (mod_dir / "build.gradle").exists()
                    )
                    has_children = any(p.startswith(mod_path + ":") for p in all_paths)
                    if entry.get("kind") == "unknown" and not has_build_file and has_children:
                        continue
                    kind = str(entry.get("kind", "unknown"))
                    deps = sorted(str(d) for d in entry.get("dependencies", []) if d)
                    build_types = sorted(str(b) for b in entry.get("build_types", []))
                    raw_flavors = entry.get("flavors", {}) or {}
                    flavors = {
                        str(k): sorted(str(v) for v in vals)
                        for k, vals in sorted(raw_flavors.items())
                    }
                    tasks = [str(t) for t in entry.get("tasks", [])]
                    variants = _variants_from_tasks(tasks) or _compute_variants(
                        build_types, flavors
                    )
                    src_dir = mod_dir / "src"
                    source_sets = (
                        sorted(p.name for p in src_dir.iterdir() if p.is_dir())
                        if src_dir.is_dir()
                        else []
                    )
                    build_text = ""
                    for bf_name in ("build.gradle.kts", "build.gradle"):
                        if (mod_dir / bf_name).exists():
                            build_text = _safe_read(mod_dir / bf_name)
                            break
                    mod_conventions = sorted(
                        {
                            m.group(1)
                            for m in _CONVENTION_PLUGIN_RE.finditer(build_text)
                            if not m.group(1).startswith(("com.android.", "org.jetbrains.kotlin."))
                        }
                    )
                    edges[mod_path] = deps
                    reverse_edges.setdefault(mod_path, [])
                    for dep in deps:
                        reverse_edges.setdefault(dep, []).append(mod_path)
                    modules.append(
                        ModuleInfo(
                            path=mod_path,
                            directory=rel_dir,
                            kind=kind,
                            dependencies=deps,
                            build_types=build_types,
                            flavors=flavors,
                            variants=variants,
                            source_sets=source_sets,
                            tasks=tasks,
                            convention_plugins=mod_conventions,
                        )
                    )
                for k in reverse_edges:
                    reverse_edges[k] = sorted(set(reverse_edges[k]))
                return ModuleGraphReport(
                    project_root=str(root),
                    modules=sorted(modules, key=lambda m: m.path),
                    edges=edges,
                    reverse_edges=reverse_edges,
                    build_logic_dirs=sorted(build_logic_dirs),
                    convention_plugins=sorted(convention_plugins),
                    version_catalogs=version_catalogs,
                    cycles=_detect_cycles(edges),
                    uncertainties=sorted(set(uncertainties)),
                    unsupported_reasons=sorted(set(unsupported)),
                    discovery_mode="gradle_live",
                    incomplete=False,
                )

    included = _discover_included_modules(root, uncertainties)
    known_set = set(included)

    modules = []
    edges = {}
    reverse_edges = {m: [] for m in included}

    for mod_path in included:
        mod_dir = _module_dir(root, mod_path)
        rel_dir = "." if mod_dir == root else mod_dir.relative_to(root).as_posix()
        build_file = None
        for bf_name in ("build.gradle.kts", "build.gradle"):
            if (mod_dir / bf_name).exists():
                build_file = mod_dir / bf_name
                break

        if build_file is None:
            uncertainties.append(
                f"Included module {mod_path} has no build.gradle(.kts) at {rel_dir}."
            )
            modules.append(ModuleInfo(path=mod_path, directory=rel_dir, kind="unknown"))
            edges[mod_path] = []
            continue

        text = _safe_read(build_file)
        if "tasks.register" in text or "androidComponents" in text:
            uncertainties.append(
                f"Module {mod_path} defines custom tasks/variants via "
                "androidComponents or tasks.register."
            )
        if "externalNativeBuild" in text or "cmake" in text.lower():
            unsupported.append(
                f"Module {mod_path} uses native/CMake build (not statically modeled)."
            )

        kind = _parse_module_kind(text)
        deps = _parse_dependencies(text, known_set, uncertainties, mod_path)
        build_types, flavors, variants, tasks = _parse_variants(kind, text)

        src_dir = mod_dir / "src"
        source_sets = (
            sorted(p.name for p in src_dir.iterdir() if p.is_dir())
            if src_dir.is_dir()
            else []
        )

        mod_conventions = sorted(
            {
                m.group(1)
                for m in _CONVENTION_PLUGIN_RE.finditer(text)
                if not m.group(1).startswith(("com.android.", "org.jetbrains.kotlin."))
            }
        )
        if kind == "unknown" and mod_conventions:
            uncertainties.append(
                f"Module {mod_path} applies convention plugin(s) {mod_conventions} "
                "whose type/tasks cannot be resolved statically."
            )

        edges[mod_path] = deps
        for dep in deps:
            reverse_edges.setdefault(dep, []).append(mod_path)

        modules.append(
            ModuleInfo(
                path=mod_path,
                directory=rel_dir,
                kind=kind,
                dependencies=deps,
                build_types=build_types,
                flavors=flavors,
                variants=variants,
                source_sets=source_sets,
                tasks=tasks,
                convention_plugins=mod_conventions,
            )
        )

    for k in reverse_edges:
        reverse_edges[k] = sorted(set(reverse_edges[k]))

    undiscovered: list[str] = []
    if any(u.startswith("Dynamic module inclusion") for u in uncertainties):
        undiscovered = _undiscovered_module_dirs(root, {m.directory for m in modules})

    cycles = _detect_cycles(edges)
    is_incomplete = bool(
        uncertainties
        or unsupported
        or any(m.kind == "unknown" for m in modules)
    )

    return ModuleGraphReport(
        project_root=str(root),
        modules=modules,
        edges=edges,
        reverse_edges=reverse_edges,
        build_logic_dirs=sorted(build_logic_dirs),
        convention_plugins=sorted(convention_plugins),
        version_catalogs=version_catalogs,
        cycles=cycles,
        uncertainties=sorted(set(uncertainties)),
        unsupported_reasons=sorted(set(unsupported)),
        discovery_mode="static_fallback",
        incomplete=is_incomplete,
        undiscovered_dirs=undiscovered,
        live_query_error=live_query_error,
    )
