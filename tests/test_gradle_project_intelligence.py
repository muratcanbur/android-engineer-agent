"""Regression tests for live Gradle project intelligence and static fallback (#43)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from aea.intelligence.graph import discover_module_graph
from aea.verification.planner import build_verification_plan


def test_static_fallback_never_invents_commented_or_interpolated_modules(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text(
        '// include(":ghost")\n'
        '/* include(":phantom") */\n'
        'listOf("app", "core").forEach { include(":$it") }\n',
        encoding="utf-8",
    )
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        'plugins { id("my.android.app") }\n// implementation(project(":ghost"))\n',
        encoding="utf-8",
    )
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "build.gradle.kts").write_text(
        'plugins { id("my.kotlin.jvm") }\n',
        encoding="utf-8",
    )

    report = discover_module_graph(tmp_path, query_gradle=False)
    mod_paths = {m.path for m in report.modules}
    assert ":ghost" not in mod_paths
    assert ":phantom" not in mod_paths
    assert ":$it" not in mod_paths
    assert report.discovery_mode == "static_fallback"
    assert report.incomplete is True
    assert any("static" in u.lower() or "dynamic" in u.lower() for u in report.uncertainties)

    plan = build_verification_plan(tmp_path, graph=report)
    assert plan.blocked is True
    assert plan.block_reason is not None


def test_unapproved_gradlew_blocks_live_gradle_query(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=tmp_path, check=True)
    (tmp_path / "settings.gradle.kts").write_text('include(":core")\n', encoding="utf-8")
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "build.gradle.kts").write_text(
        'plugins { id("my.unknown.plugin") }\n', encoding="utf-8"
    )
    gw = tmp_path / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    sentinel = tmp_path / "WRAPPER_RAN"
    gw.write_text(f"#!/bin/sh\ntouch {sentinel}\nexit 0\n", encoding="utf-8")

    report = discover_module_graph(tmp_path, query_gradle=True)
    assert not sentinel.exists()
    assert report.discovery_mode == "static_fallback"
    assert report.incomplete is True
    assert any("unapproved" in u.lower() or "authority" in u.lower() for u in report.uncertainties)


@pytest.mark.skipif(not shutil.which("gradle"), reason="System gradle not installed")
def test_live_gradle_query_discovers_dynamic_includes_and_convention_plugins(
    tmp_path: Path,
) -> None:
    # Real multi-module Gradle project with buildSrc convention plugin + dynamic includes
    (tmp_path / "settings.gradle.kts").write_text(
        'rootProject.name = "LiveDyn"\n'
        '// include(":ghost")\n'
        'listOf("app", "core").forEach { include(":$it") }\n',
        encoding="utf-8",
    )
    (tmp_path / "buildSrc").mkdir()
    (tmp_path / "buildSrc" / "build.gradle.kts").write_text(
        "plugins { `groovy-gradle-plugin` }\nrepositories { mavenCentral() }\n",
        encoding="utf-8",
    )
    (tmp_path / "buildSrc" / "src" / "main" / "groovy").mkdir(parents=True)
    (tmp_path / "buildSrc" / "src" / "main" / "groovy" / "my.java.lib.gradle").write_text(
        "plugins { id 'java-library' }\n",
        encoding="utf-8",
    )
    (tmp_path / "core").mkdir()
    (tmp_path / "core" / "build.gradle.kts").write_text(
        'plugins { id("my.java.lib") }\n',
        encoding="utf-8",
    )
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        'plugins { id("my.java.lib") }\ndependencies { implementation(project(":core")) }\n',
        encoding="utf-8",
    )

    report = discover_module_graph(tmp_path, query_gradle=True, allow_system_gradle=True)
    assert report.discovery_mode == "gradle_live"
    assert report.incomplete is False

    mod_paths = {m.path for m in report.modules}
    assert mod_paths == {":app", ":core"}
    assert ":ghost" not in mod_paths
    assert ":$it" not in mod_paths
    assert report.edges == {":app": [":core"], ":core": []}

    app_mod = next(m for m in report.modules if m.path == ":app")
    assert app_mod.kind == "jvm_lib"
    assert "test" in app_mod.tasks
