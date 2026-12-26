"""Tests for run-scoped change impact analysis (#26)."""

from __future__ import annotations

from pathlib import Path

from aea.intelligence.graph import ModuleGraphReport, ModuleInfo
from aea.intelligence.impact import analyze_change_impact
from aea.snapshot import ChangeSnapshot


def _sample_graph(root: Path) -> ModuleGraphReport:
    return ModuleGraphReport(
        project_root=str(root),
        modules=[
            ModuleInfo(
                path=":app",
                directory="app",
                kind="android_app",
                dependencies=[":feature:home", ":core:ui"],
            ),
            ModuleInfo(
                path=":feature:home",
                directory="feature/home",
                kind="android_lib",
                dependencies=[":core:ui", ":core:data"],
            ),
            ModuleInfo(path=":core:ui", directory="core/ui", kind="android_lib", dependencies=[]),
            ModuleInfo(path=":core:data", directory="core/data", kind="jvm_lib", dependencies=[]),
        ],
        edges={
            ":app": [":feature:home", ":core:ui"],
            ":feature:home": [":core:ui", ":core:data"],
            ":core:ui": [],
            ":core:data": [],
        },
        reverse_edges={
            ":app": [],
            ":feature:home": [":app"],
            ":core:ui": [":app", ":feature:home"],
            ":core:data": [":feature:home"],
        },
    )


def _snap(
    root: Path,
    changed: tuple[str, ...] = (),
    deleted: tuple[str, ...] = (),
    renamed: tuple[tuple[str, str], ...] = (),
    untracked: tuple[str, ...] = (),
) -> ChangeSnapshot:
    return ChangeSnapshot(
        base_sha="abc123",
        repo_identity="/repo/.git",
        worktree_path=str(root),
        changed_files=changed,
        deleted_files=deleted,
        renamed_files=renamed,
        untracked_files=untracked,
        diff_text="",
        candidate_hash="cand-999",
    )


def test_leaf_app_feature_change_is_module_scoped(tmp_path: Path) -> None:
    graph = _sample_graph(tmp_path)
    report = analyze_change_impact(
        _snap(tmp_path, changed=("app/src/main/kotlin/MainActivity.kt",)),
        graph=graph,
    )
    assert report.candidate_hash == "cand-999"
    assert report.scope == "module_scoped"
    assert report.directly_affected_modules == [":app"]
    assert report.transitively_affected_modules == []
    assert report.all_affected_modules == [":app"]


def test_shared_core_change_propagates_transitively(tmp_path: Path) -> None:
    graph = _sample_graph(tmp_path)
    report = analyze_change_impact(
        _snap(tmp_path, changed=("core/data/src/main/kotlin/Repo.kt",)),
        graph=graph,
    )
    assert report.scope == "cross_cutting"
    assert report.directly_affected_modules == [":core:data"]
    assert report.transitively_affected_modules == [":app", ":feature:home"]
    assert report.all_affected_modules == [":app", ":core:data", ":feature:home"]


def test_build_logic_change_escalates_to_full_project(tmp_path: Path) -> None:
    graph = _sample_graph(tmp_path)
    report = analyze_change_impact(
        _snap(tmp_path, changed=("gradle/libs.versions.toml",)),
        graph=graph,
    )
    assert report.scope == "full_project"
    assert len(report.escalation_reasons) == 1
    assert report.all_affected_modules == [":app", ":core:data", ":core:ui", ":feature:home"]


def test_renamed_and_deleted_paths_handled(tmp_path: Path) -> None:
    graph = _sample_graph(tmp_path)
    report = analyze_change_impact(
        _snap(
            tmp_path,
            deleted=("core/ui/src/main/res/layout/old.xml",),
            renamed=(("feature/home/src/main/kotlin/Old.kt", "app/src/main/kotlin/New.kt"),),
        ),
        graph=graph,
    )
    assert set(report.directly_affected_modules) == {":app", ":core:ui", ":feature:home"}
    kinds = {f.change_kind for f in report.file_impacts}
    assert kinds == {"deleted", "renamed"}


def test_test_only_change_does_not_propagate_to_dependents(tmp_path: Path) -> None:
    graph = _sample_graph(tmp_path)
    report = analyze_change_impact(
        _snap(tmp_path, changed=("core/data/src/test/kotlin/RepoTest.kt",)),
        graph=graph,
    )
    assert report.scope == "module_scoped"
    assert report.directly_affected_modules == [":core:data"]
    assert report.transitively_affected_modules == []
