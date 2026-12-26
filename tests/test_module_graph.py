"""Tests for module graph, variants, flavors, and convention plugin discovery (#21)."""

from __future__ import annotations

from pathlib import Path

from aea.intelligence.graph import discover_module_graph

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_sample_app_module_graph() -> None:
    report = discover_module_graph(SAMPLE_APP)
    assert [m.path for m in report.modules] == [":app", ":core:data"]
    assert report.edges == {":app": [":core:data"], ":core:data": []}
    assert report.reverse_edges == {":app": [], ":core:data": [":app"]}
    assert report.cycles == []
    assert report.version_catalogs == ["gradle/libs.versions.toml"]

    app_mod = next(m for m in report.modules if m.path == ":app")
    assert app_mod.kind == "android_app"
    assert "debug" in app_mod.variants
    assert "assembleDebug" in app_mod.tasks
    assert "testDebugUnitTest" in app_mod.tasks


def test_single_module_flavored_project(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text('rootProject.name = "Single"\n', encoding="utf-8")
    (tmp_path / "build.gradle.kts").write_text(
        """
plugins {
    id("com.android.application")
}
android {
    flavorDimensions += "tier"
    productFlavors {
        create("free") {
            dimension = "tier"
        }
        create("pro") {
            dimension = "tier"
        }
    }
    buildTypes {
        release {}
        debug {}
    }
}
""",
        encoding="utf-8",
    )
    (tmp_path / "src" / "main").mkdir(parents=True)
    (tmp_path / "src" / "free").mkdir(parents=True)

    report = discover_module_graph(tmp_path)
    assert [m.path for m in report.modules] == [":"]
    mod = report.modules[0]
    assert mod.flavors == {"tier": ["free", "pro"]}
    assert mod.variants == ["freeDebug", "freeRelease", "proDebug", "proRelease"]
    assert "testFreeDebugUnitTest" in mod.tasks
    assert "lintProDebug" in mod.tasks
    assert mod.source_sets == ["free", "main"]


def test_cycles_build_logic_and_uncertainties(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text(
        'include(":a", ":b")\nlistOf<String>().forEach { include(it) }\n', encoding="utf-8"
    )
    (tmp_path / "build-logic" / "convention").mkdir(parents=True)
    (tmp_path / "build-logic" / "convention" / "build.gradle.kts").write_text(
        'plugins { id("my.android.library") }\n', encoding="utf-8"
    )
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "build.gradle.kts").write_text(
        """
plugins { id("com.android.library"); id("my.android.library") }
dependencies { implementation(project(":b")) }
android { externalNativeBuild { cmake {} } }
""",
        encoding="utf-8",
    )
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "build.gradle.kts").write_text(
        """
plugins { id("com.android.library") }
dependencies { implementation(project(":a")) }
""",
        encoding="utf-8",
    )

    report = discover_module_graph(tmp_path)
    assert report.build_logic_dirs == ["build-logic"]
    assert "my.android.library" in report.convention_plugins
    assert report.cycles == [[":a", ":b", ":a"]]
    assert any("Dynamic module inclusion" in u for u in report.uncertainties)
    assert any("CMake" in u for u in report.unsupported_reasons)
