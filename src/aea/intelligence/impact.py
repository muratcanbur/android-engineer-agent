"""Run-scoped change impact analysis tied to canonical ChangeSnapshot and ModuleGraphReport."""

from __future__ import annotations

from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from aea.intelligence.graph import ModuleGraphReport, ModuleInfo, discover_module_graph
from aea.paths import normalize_rel_path
from aea.snapshot import ChangeSnapshot

_ROOT_BUILD_FILES = {
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "gradle.properties",
    "gradle/libs.versions.toml",
}

_DOC_EXTENSIONS = {".md", ".txt", ".rst", ".adoc"}


@dataclass(frozen=True)
class FileImpact:
    """Explainable impact classification for a single changed path."""

    path: str
    change_kind: str  # "modified" | "added" | "deleted" | "renamed"
    category: str  # "source" | "test" | "resource" | "manifest" | "build" | "build_logic" | ...
    owner_module: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ImpactReport:
    """Explainable impact report bound to a candidate_hash."""

    candidate_hash: str
    base_sha: str
    scope: str  # "none" | "module_scoped" | "cross_cutting" | "full_project"
    directly_affected_modules: list[str] = field(default_factory=list)
    transitively_affected_modules: list[str] = field(default_factory=list)
    all_affected_modules: list[str] = field(default_factory=list)
    escalation_reasons: list[str] = field(default_factory=list)
    file_impacts: list[FileImpact] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate_hash": self.candidate_hash,
            "base_sha": self.base_sha,
            "scope": self.scope,
            "directly_affected_modules": self.directly_affected_modules,
            "transitively_affected_modules": self.transitively_affected_modules,
            "all_affected_modules": self.all_affected_modules,
            "escalation_reasons": self.escalation_reasons,
            "file_impacts": [f.to_dict() for f in self.file_impacts],
        }


def _classify_path(rel_path: str) -> str:
    norm = normalize_rel_path(rel_path)
    p = Path(norm)
    if norm in _ROOT_BUILD_FILES or norm.startswith(("build-logic/", "buildSrc/", "gradle/")):
        return "build_logic"
    if p.name in ("build.gradle", "build.gradle.kts"):
        return "build"
    if p.name.endswith((".gradle", ".gradle.kts", ".versions.toml")):
        return "build_logic"  # a shared script or catalog; any module may use it
    if p.name == "AndroidManifest.xml":
        return "manifest"
    if (
        "/src/test/" in f"/{norm}"
        or "/src/androidTest/" in f"/{norm}"
        or norm.startswith(("src/test/", "src/androidTest/"))
    ):
        return "test"
    if "/src/main/res/" in f"/{norm}" or "/res/" in f"/{norm}":
        return "resource"
    if p.suffix in (".kt", ".java"):
        return "source"
    if p.suffix in _DOC_EXTENSIONS and "src" not in p.parts and p.name != "CMakeLists.txt":
        return "docs"
    return "unknown"


def is_docs_only(snapshot: ChangeSnapshot) -> bool:
    """Return True if nothing that Gradle builds has changed."""
    paths = {*snapshot.changed_files, *(old for old, _ in snapshot.renamed_files)}
    return bool(paths) and all(_classify_path(path) == "docs" for path in paths)


def _find_owner_module(rel_path: str, modules: list[ModuleInfo]) -> str | None:
    """Return the deepest module directory owning rel_path."""
    norm = normalize_rel_path(rel_path)
    best: ModuleInfo | None = None
    best_len = -1
    for mod in modules:
        mdir = mod.directory.strip("/")
        if mdir == ".":
            if best_len < 0:
                best = mod
                best_len = 0
        elif (norm == mdir or norm.startswith(mdir + "/")) and len(mdir) > best_len:
            best = mod
            best_len = len(mdir)
    return best.path if best else None


def _transitive_dependents(
    seeds: set[str],
    reverse_edges: dict[str, list[str]],
) -> set[str]:
    visited: set[str] = set()
    queue = deque(sorted(seeds))
    while queue:
        cur = queue.popleft()
        for dep in reverse_edges.get(cur, []):
            if dep not in visited and dep not in seeds:
                visited.add(dep)
                queue.append(dep)
    return visited


def analyze_change_impact(
    snapshot: ChangeSnapshot,
    graph: ModuleGraphReport | None = None,
) -> ImpactReport:
    """Compute an explainable, run-scoped change impact report for a ChangeSnapshot."""
    if graph is None:
        graph = discover_module_graph(Path(snapshot.worktree_path))

    all_module_paths = [m.path for m in graph.modules]
    direct: set[str] = set()
    propagate_from: set[str] = set()
    escalation_reasons: list[str] = []
    file_impacts: list[FileImpact] = []
    escalate_full = False

    def _process(path: str, change_kind: str) -> None:
        nonlocal escalate_full
        cat = _classify_path(path)
        owner = _find_owner_module(path, graph.modules)

        if cat == "build_logic":
            escalate_full = True
            reason = f"Global build logic or version catalog change ({path}) affects all modules."
            escalation_reasons.append(reason)
            file_impacts.append(
                FileImpact(
                    path=path,
                    change_kind=change_kind,
                    category=cat,
                    owner_module=None,
                    reason=reason,
                )
            )
            return

        if cat == "docs":
            file_impacts.append(
                FileImpact(
                    path=path,
                    change_kind=change_kind,
                    category=cat,
                    owner_module=owner,
                    reason="Documentation-only change.",
                )
            )
            return

        in_root_only = owner == ":" and len(graph.modules) > 1 and not path.startswith("src/")
        if owner is None or in_root_only:
            escalate_full = True
            reason = f"Unmapped or root-level change ({path}) could not be scoped to a module."
            escalation_reasons.append(reason)
            file_impacts.append(
                FileImpact(
                    path=path,
                    change_kind=change_kind,
                    category=cat,
                    owner_module=None,
                    reason=reason,
                )
            )
            return

        direct.add(owner)
        if cat == "test":
            reason = (
                f"Test-only {change_kind} in {owner}; dependents do not require re-propagation."
            )
        else:
            propagate_from.add(owner)
            reason = f"{cat.capitalize()} {change_kind} in {owner}; impacts {owner} and dependents."

        file_impacts.append(
            FileImpact(
                path=path,
                change_kind=change_kind,
                category=cat,
                owner_module=owner,
                reason=reason,
            )
        )

    renamed_new = {new for _, new in snapshot.renamed_files}
    deleted_set = set(snapshot.deleted_files)
    untracked_set = set(snapshot.untracked_files)

    for old_path, new_path in snapshot.renamed_files:
        _process(old_path, "renamed")
        _process(new_path, "renamed")

    for path in snapshot.deleted_files:
        _process(path, "deleted")

    for path in snapshot.untracked_files:
        _process(path, "added")

    for path in snapshot.changed_files:
        if path in renamed_new or path in deleted_set or path in untracked_set:
            continue
        _process(path, "modified")

    if not file_impacts:
        return ImpactReport(
            candidate_hash=snapshot.candidate_hash,
            base_sha=snapshot.base_sha,
            scope="none",
        )

    if graph.uncertainties and direct:
        escalation_reasons.append(
            "Module graph has static discovery uncertainties; consider full verification."
        )

    transitive = _transitive_dependents(propagate_from, graph.reverse_edges)

    if escalate_full:
        scope = "full_project"
        all_affected = sorted(set(all_module_paths) | direct | transitive)
    elif transitive:
        scope = "cross_cutting"
        all_affected = sorted(direct | transitive)
    elif direct:
        scope = "module_scoped"
        all_affected = sorted(direct)
    else:
        scope = "none"
        all_affected = []

    return ImpactReport(
        candidate_hash=snapshot.candidate_hash,
        base_sha=snapshot.base_sha,
        scope=scope,
        directly_affected_modules=sorted(direct),
        transitively_affected_modules=sorted(transitive),
        all_affected_modules=all_affected,
        escalation_reasons=sorted(set(escalation_reasons)),
        file_impacts=file_impacts,
    )
