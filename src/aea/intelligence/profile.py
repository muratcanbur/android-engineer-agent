"""Deterministic, read-only Android project discovery and profiling."""

from __future__ import annotations

import re
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

_IGNORED_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    "build",
    ".cxx",
    ".kotlin",
    "node_modules",
    "__pycache__",
}

_GRADLE_WRAPPER_RE = re.compile(
    r"distributionUrl\s*=.*gradle-([0-9]+(?:\.[0-9]+)*(?:-[a-zA-Z0-9.]+)?)-"
)
_AGP_CLASSPATH_RE = re.compile(
    r"com\.android\.tools\.build:gradle:([0-9]+(?:\.[0-9]+)*(?:-[a-zA-Z0-9.]+)?)"
)
_AGP_PLUGIN_RE = re.compile(
    r"""id\s*\(\s*["']com\.android\.(?:application|library)["']\s*\)\s*version\s*["']([^"']+)["']"""
)
_KOTLIN_PLUGIN_RE = re.compile(
    r"""(?:id\s*\(\s*["']org\.jetbrains\.kotlin\.android["']\s*\)\s*version\s*["']([^"']+)["']|kotlin_version\s*=\s*["']([^"']+)["'])"""
)
_COMPILE_SDK_RE = re.compile(r"\bcompileSdk(?:Version)?\s*(?:=|\s)\s*(\d+)")
_MIN_SDK_RE = re.compile(r"\bminSdk(?:Version)?\s*(?:=|\s)\s*(\d+)")
_TARGET_SDK_RE = re.compile(r"\btargetSdk(?:Version)?\s*(?:=|\s)\s*(\d+)")
_JVM_TARGET_RE = re.compile(
    r"""\b(?:jvmTarget\s*=\s*["'](\d+(?:\.\d+)?)["']"""
    r"""|JavaVersion\.VERSION_(\d+(?:_\d+)?)"""
    r"""|JavaLanguageVersion\.of\((\d+)\))"""
)


@dataclass(frozen=True)
class ProfileValue:
    """A discovered metadata attribute with explicit provenance status and source evidence."""

    value: Any = None
    status: str = "unknown"  # "observed" | "inferred" | "unknown"
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class StackSignal:
    """A detected technology or framework signal with provenance and evidence."""

    name: str
    status: str  # "observed" | "inferred"
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AndroidProjectProfile:
    """Deterministic profile of an Android repository."""

    project_root: str
    is_android_project: bool
    languages: list[StackSignal] = field(default_factory=list)
    ui_toolkits: list[StackSignal] = field(default_factory=list)
    module_types: list[StackSignal] = field(default_factory=list)
    di: list[StackSignal] = field(default_factory=list)
    navigation: list[StackSignal] = field(default_factory=list)
    persistence: list[StackSignal] = field(default_factory=list)
    test_stack: list[StackSignal] = field(default_factory=list)
    metadata: dict[str, ProfileValue] = field(default_factory=dict)
    build_dsl: str = "unknown"  # "kts" | "groovy" | "mixed" | "unknown"
    version_catalog: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_root": self.project_root,
            "is_android_project": self.is_android_project,
            "languages": [s.to_dict() for s in self.languages],
            "ui_toolkits": [s.to_dict() for s in self.ui_toolkits],
            "module_types": [s.to_dict() for s in self.module_types],
            "di": [s.to_dict() for s in self.di],
            "navigation": [s.to_dict() for s in self.navigation],
            "persistence": [s.to_dict() for s in self.persistence],
            "test_stack": [s.to_dict() for s in self.test_stack],
            "metadata": {k: v.to_dict() for k, v in self.metadata.items()},
            "build_dsl": self.build_dsl,
            "version_catalog": self.version_catalog,
        }


def _iter_project_files(root: Path) -> list[Path]:
    """Walk project files deterministically, skipping build/VCS caches."""
    files: list[Path] = []
    if not root.exists() or not root.is_dir():
        return files
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in _IGNORED_DIRS for part in rel_parts):
            continue
        files.append(path)
    return files


def _safe_read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _add_signal(
    buckets: dict[str, tuple[str, set[str]]],
    name: str,
    evidence: str,
    status: str = "observed",
) -> None:
    existing_status, ev_set = buckets.get(name, (status, set()))
    # "observed" takes precedence over "inferred"
    merged_status = (
        "observed" if (existing_status == "observed" or status == "observed") else "inferred"
    )
    ev_set.add(evidence)
    buckets[name] = (merged_status, ev_set)


def _to_signals(buckets: dict[str, tuple[str, set[str]]]) -> list[StackSignal]:
    return [
        StackSignal(name=name, status=status, evidence=sorted(ev)[:10])
        for name, (status, ev) in sorted(buckets.items())
    ]


def _scan_text_signals(
    rel: str,
    text: str,
    module_types: dict[str, tuple[str, set[str]]],
    ui_toolkits: dict[str, tuple[str, set[str]]],
    di: dict[str, tuple[str, set[str]]],
    navigation: dict[str, tuple[str, set[str]]],
    persistence: dict[str, tuple[str, set[str]]],
    test_stack: dict[str, tuple[str, set[str]]],
) -> None:
    lower = text.lower()

    # Module types
    if "com.android.application" in lower or "android.application" in lower:
        _add_signal(module_types, "application", rel)
    if "com.android.library" in lower or "android.library" in lower:
        _add_signal(module_types, "library", rel)
    if "com.android.dynamic-feature" in lower:
        _add_signal(module_types, "dynamic_feature", rel)
    if "com.android.test" in lower:
        _add_signal(module_types, "android_test", rel)
    if (
        "org.jetbrains.kotlin.jvm" in lower
        or "kotlin-jvm" in lower
        or 'id("java-library")' in lower
    ):
        _add_signal(module_types, "jvm_library", rel)

    # UI toolkits
    if "compose" in lower and (
        "androidx.compose" in lower
        or "composeoptions" in lower
        or "kotlin.plugin.compose" in lower
        or ("buildfeatures" in lower and "compose" in lower)
    ):
        _add_signal(ui_toolkits, "compose", rel)
    if "viewbinding" in lower or "databinding" in lower:
        _add_signal(ui_toolkits, "xml", rel)

    # DI
    if "dagger.hilt" in lower or "hilt-android" in lower or "hilt.android" in lower:
        _add_signal(di, "hilt", rel)
    elif "com.google.dagger" in lower:
        _add_signal(di, "dagger", rel)
    if "io.insert-koin" in lower or "koin-android" in lower:
        _add_signal(di, "koin", rel)

    # Navigation
    if "navigation-compose" in lower or "androidx.navigation.compose" in lower:
        _add_signal(navigation, "navigation_compose", rel)
    if "navigation-fragment" in lower or "androidx.navigation.fragment" in lower:
        _add_signal(navigation, "navigation_fragment", rel)
    if "com.slack.circuit" in lower or "circuit-foundation" in lower:
        _add_signal(navigation, "circuit", rel)
    if "cafe.adriel.voyager" in lower:
        _add_signal(navigation, "voyager", rel)

    # Persistence
    if "androidx.room" in lower or "room-runtime" in lower or "room-ktx" in lower:
        _add_signal(persistence, "room", rel)
    if "androidx.datastore" in lower or "datastore-preferences" in lower:
        _add_signal(persistence, "datastore", rel)
    if "app.cash.sqldelight" in lower or "com.squareup.sqldelight" in lower:
        _add_signal(persistence, "sqldelight", rel)
    if "sharedpreferences" in lower or "preferencemanager" in lower:
        _add_signal(persistence, "shared_preferences", rel, status="inferred")

    # Test stack
    if "junit:junit" in lower or "libs.junit" in lower or "junit =" in lower:
        _add_signal(test_stack, "junit4", rel)
    if "org.junit.jupiter" in lower or "junit-jupiter" in lower:
        _add_signal(test_stack, "junit5", rel)
    if "kotlinx-coroutines-test" in lower or "kotlinx.coroutines.test" in lower:
        _add_signal(test_stack, "coroutines_test", rel)
    if "app.cash.turbine" in lower:
        _add_signal(test_stack, "turbine", rel)
    if "io.mockk" in lower:
        _add_signal(test_stack, "mockk", rel)
    if "org.mockito" in lower:
        _add_signal(test_stack, "mockito", rel)
    if "com.google.truth" in lower:
        _add_signal(test_stack, "truth", rel)
    if "org.robolectric" in lower:
        _add_signal(test_stack, "robolectric", rel)
    if "ui-test-junit4" in lower:
        _add_signal(test_stack, "compose_ui_test", rel)
    if "androidx.test.espresso" in lower or "espresso-core" in lower:
        _add_signal(test_stack, "espresso", rel)


def _parse_version_catalog(path: Path, rel: str) -> dict[str, str]:
    """Extract key versions from gradle/libs.versions.toml if valid TOML."""
    try:
        data = tomllib.loads(_safe_read(path))
    except tomllib.TOMLDecodeError:
        return {}
    versions = data.get("versions", {})
    if not isinstance(versions, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in versions.items():
        if isinstance(v, str):
            out[str(k)] = v
    return out


def discover_project_profile(project_root: Path) -> AndroidProjectProfile:
    """Discover a deterministic, read-only profile of an Android project."""
    root = project_root.resolve()
    files = _iter_project_files(root)

    languages: dict[str, tuple[str, set[str]]] = {}
    ui_toolkits: dict[str, tuple[str, set[str]]] = {}
    module_types: dict[str, tuple[str, set[str]]] = {}
    di: dict[str, tuple[str, set[str]]] = {}
    navigation: dict[str, tuple[str, set[str]]] = {}
    persistence: dict[str, tuple[str, set[str]]] = {}
    test_stack: dict[str, tuple[str, set[str]]] = {}

    kts_count = 0
    groovy_count = 0
    version_catalog_rel: str | None = None
    manifest_found = False

    compile_sdks: list[tuple[int, str]] = []
    min_sdks: list[tuple[int, str]] = []
    target_sdks: list[tuple[int, str]] = []
    agp_versions: list[tuple[str, str, str]] = []
    kotlin_versions: list[tuple[str, str, str]] = []
    jdk_versions: list[tuple[str, str, str]] = []
    wrapper_version = ProfileValue()
    wrapper_present = False

    for path in files:
        rel = path.relative_to(root).as_posix()
        name = path.name

        if path.suffix == ".kt":
            _add_signal(languages, "kotlin", rel)
        elif path.suffix == ".java":
            _add_signal(languages, "java", rel)
        elif name == "AndroidManifest.xml":
            manifest_found = True
        elif path.suffix == ".xml" and "/res/layout" in f"/{rel}":
            _add_signal(ui_toolkits, "xml", rel)

        if name == "gradlew":
            wrapper_present = True
        elif rel == "gradle/wrapper/gradle-wrapper.properties":
            wrapper_present = True
            text = _safe_read(path)
            m = _GRADLE_WRAPPER_RE.search(text)
            if m:
                wrapper_version = ProfileValue(value=m.group(1), status="observed", evidence=[rel])

        if rel == "gradle/libs.versions.toml":
            version_catalog_rel = rel
            text = _safe_read(path)
            _scan_text_signals(
                rel, text, module_types, ui_toolkits, di, navigation, persistence, test_stack
            )
            versions = _parse_version_catalog(path, rel)
            for key in ("agp", "androidGradlePlugin"):
                if key in versions:
                    agp_versions.append((versions[key], "observed", rel))
            if "kotlin" in versions:
                kotlin_versions.append((versions["kotlin"], "observed", rel))
            for key in ("compileSdk", "compile-sdk"):
                if key in versions and versions[key].isdigit():
                    compile_sdks.append((int(versions[key]), rel))
            for key in ("minSdk", "min-sdk"):
                if key in versions and versions[key].isdigit():
                    min_sdks.append((int(versions[key]), rel))
            for key in ("targetSdk", "target-sdk"):
                if key in versions and versions[key].isdigit():
                    target_sdks.append((int(versions[key]), rel))

        if name in ("build.gradle.kts", "settings.gradle.kts"):
            kts_count += 1
        elif name in ("build.gradle", "settings.gradle"):
            groovy_count += 1

        if name in ("build.gradle.kts", "build.gradle", "settings.gradle.kts", "settings.gradle"):
            text = _safe_read(path)
            _scan_text_signals(
                rel, text, module_types, ui_toolkits, di, navigation, persistence, test_stack
            )

            for m in _COMPILE_SDK_RE.finditer(text):
                compile_sdks.append((int(m.group(1)), rel))
            for m in _MIN_SDK_RE.finditer(text):
                min_sdks.append((int(m.group(1)), rel))
            for m in _TARGET_SDK_RE.finditer(text):
                target_sdks.append((int(m.group(1)), rel))

            for m in _AGP_CLASSPATH_RE.finditer(text):
                agp_versions.append((m.group(1), "observed", rel))
            for m in _AGP_PLUGIN_RE.finditer(text):
                agp_versions.append((m.group(1), "observed", rel))
            for m in _KOTLIN_PLUGIN_RE.finditer(text):
                ver = m.group(1) or m.group(2)
                if ver:
                    kotlin_versions.append((ver, "observed", rel))

            for m in _JVM_TARGET_RE.finditer(text):
                ver = (m.group(1) or m.group(2) or m.group(3) or "").replace("_", ".")
                if ver:
                    jdk_versions.append((ver, "observed", rel))

        if name == ".java-version":
            ver = _safe_read(path).strip()
            if ver:
                jdk_versions.append((ver, "observed", rel))

    if kts_count and groovy_count:
        build_dsl = "mixed"
    elif kts_count:
        build_dsl = "kts"
    elif groovy_count:
        build_dsl = "groovy"
    else:
        build_dsl = "unknown"

    is_android = manifest_found or any(
        mt in module_types for mt in ("application", "library", "dynamic_feature", "android_test")
    )

    def _pick_int(items: list[tuple[int, str]], agg: str = "max") -> ProfileValue:
        if not items:
            return ProfileValue()
        chosen = max(v for v, _ in items) if agg == "max" else min(v for v, _ in items)
        evs = sorted({ev for v, ev in items if v == chosen})
        return ProfileValue(value=chosen, status="observed", evidence=evs)

    def _pick_str(items: list[tuple[str, str, str]]) -> ProfileValue:
        if not items:
            return ProfileValue()
        val, status, _ = items[0]
        evs = sorted({ev for v, _, ev in items if v == val})
        return ProfileValue(value=val, status=status, evidence=evs)

    # Infer JDK if not explicitly configured but AGP 8+ is observed
    jdk_meta = _pick_str(jdk_versions)
    agp_meta = _pick_str(agp_versions)
    if jdk_meta.status == "unknown" and agp_meta.status == "observed":
        major = str(agp_meta.value).split(".")[0]
        if major.isdigit() and int(major) >= 8:
            jdk_meta = ProfileValue(
                value="17",
                status="inferred",
                evidence=[f"inferred from AGP {agp_meta.value} minimum JDK 17 requirement"],
            )

    metadata = {
        "compile_sdk": _pick_int(compile_sdks, "max"),
        "min_sdk": _pick_int(min_sdks, "min"),
        "target_sdk": _pick_int(target_sdks, "max"),
        "agp_version": agp_meta,
        "kotlin_version": _pick_str(kotlin_versions),
        "jdk_version": jdk_meta,
        "gradle_wrapper_version": wrapper_version,
        "gradle_wrapper_present": ProfileValue(
            value=wrapper_present,
            status="observed" if wrapper_present else "unknown",
            evidence=["gradlew"] if (root / "gradlew").exists() else [],
        ),
    }

    return AndroidProjectProfile(
        project_root=str(root),
        is_android_project=is_android,
        languages=_to_signals(languages),
        ui_toolkits=_to_signals(ui_toolkits),
        module_types=_to_signals(module_types),
        di=_to_signals(di),
        navigation=_to_signals(navigation),
        persistence=_to_signals(persistence),
        test_stack=_to_signals(test_stack),
        metadata=metadata,
        build_dsl=build_dsl,
        version_catalog=version_catalog_rel,
    )
