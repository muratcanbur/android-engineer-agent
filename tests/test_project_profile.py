"""Tests for deterministic Android project discovery and profiling (#16)."""

from __future__ import annotations

from pathlib import Path

from aea.intelligence.profile import discover_project_profile

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_sample_app_profile_is_deterministic_and_observed() -> None:
    p1 = discover_project_profile(SAMPLE_APP)
    p2 = discover_project_profile(SAMPLE_APP)
    assert p1.to_dict() == p2.to_dict()
    assert p1.is_android_project is True
    assert p1.build_dsl == "kts"
    assert p1.version_catalog == "gradle/libs.versions.toml"

    assert [s.name for s in p1.languages] == ["kotlin"]
    assert {s.name for s in p1.module_types} >= {"application", "jvm_library"}
    assert {s.name for s in p1.test_stack} >= {"junit4", "coroutines_test"}

    assert p1.metadata["compile_sdk"].value == 35
    assert p1.metadata["compile_sdk"].status == "observed"
    assert p1.metadata["min_sdk"].value == 26
    assert p1.metadata["target_sdk"].value == 35
    assert p1.metadata["agp_version"].value == "8.7.3"
    assert p1.metadata["kotlin_version"].value == "2.2.21"
    assert p1.metadata["jdk_version"].value == "17"


def test_legacy_groovy_java_xml_project(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle").write_text("include ':app'\n", encoding="utf-8")
    (tmp_path / "build.gradle").write_text(
        """
buildscript {
    ext.kotlin_version = '1.8.20'
    dependencies {
        classpath 'com.android.tools.build:gradle:7.4.2'
    }
}
""",
        encoding="utf-8",
    )
    app = tmp_path / "app"
    (app / "src" / "main" / "java" / "com" / "legacy").mkdir(parents=True)
    (app / "src" / "main" / "java" / "com" / "legacy" / "MainActivity.java").write_text(
        "class MainActivity {}\n", encoding="utf-8"
    )
    (app / "src" / "main" / "res" / "layout").mkdir(parents=True)
    (app / "src" / "main" / "res" / "layout" / "activity_main.xml").write_text(
        "<LinearLayout/>\n", encoding="utf-8"
    )
    (app / "src" / "main" / "AndroidManifest.xml").write_text("<manifest/>\n", encoding="utf-8")
    (app / "build.gradle").write_text(
        """
apply plugin: 'com.android.application'
android {
    compileSdkVersion 33
    defaultConfig {
        minSdkVersion 21
        targetSdkVersion 33
    }
}
dependencies {
    implementation 'androidx.room:room-runtime:2.5.0'
    testImplementation 'junit:junit:4.13.2'
}
""",
        encoding="utf-8",
    )
    wrapper = tmp_path / "gradle" / "wrapper"
    wrapper.mkdir(parents=True)
    (wrapper / "gradle-wrapper.properties").write_text(
        "distributionUrl=https\\://services.gradle.org/distributions/gradle-7.5-bin.zip\n",
        encoding="utf-8",
    )

    profile = discover_project_profile(tmp_path)
    assert profile.is_android_project is True
    assert profile.build_dsl == "groovy"
    assert [s.name for s in profile.languages] == ["java"]
    assert [s.name for s in profile.ui_toolkits] == ["xml"]
    assert [s.name for s in profile.persistence] == ["room"]
    assert profile.metadata["agp_version"].value == "7.4.2"
    assert profile.metadata["kotlin_version"].value == "1.8.20"
    assert profile.metadata["gradle_wrapper_version"].value == "7.5"
    assert profile.metadata["jdk_version"].status == "unknown"


def test_mixed_project_with_compose_hilt_nav_and_inferred_jdk(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text(
        'include(":app", ":feature:home")\n', encoding="utf-8"
    )
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        """
plugins {
    id("com.android.application") version "8.5.0"
    id("org.jetbrains.kotlin.android") version "2.0.0"
}
android {
    compileSdk = 34
    buildFeatures { compose = true }
}
dependencies {
    implementation("com.google.dagger:hilt-android:2.51")
    implementation("androidx.navigation:navigation-compose:2.8.0")
    implementation("androidx.datastore:datastore-preferences:1.1.1")
    testImplementation("io.mockk:mockk:1.13.10")
    testImplementation("app.cash.turbine:turbine:1.1.0")
    testImplementation("org.robolectric:robolectric:4.12")
}
""",
        encoding="utf-8",
    )
    (tmp_path / "feature" / "home").mkdir(parents=True)
    (tmp_path / "feature" / "home" / "build.gradle").write_text(
        "apply plugin: 'com.android.library'\n", encoding="utf-8"
    )
    (tmp_path / "feature" / "home" / "src" / "main" / "res" / "layout").mkdir(parents=True)
    (tmp_path / "feature" / "home" / "src" / "main" / "res" / "layout" / "legacy.xml").write_text(
        "<FrameLayout/>\n", encoding="utf-8"
    )

    profile = discover_project_profile(tmp_path)
    assert profile.build_dsl == "mixed"
    assert {s.name for s in profile.ui_toolkits} == {"compose", "xml"}
    assert {s.name for s in profile.di} == {"hilt"}
    assert {s.name for s in profile.navigation} == {"navigation_compose"}
    assert {s.name for s in profile.persistence} == {"datastore"}
    assert {s.name for s in profile.test_stack} == {"mockk", "robolectric", "turbine"}
    assert profile.metadata["jdk_version"].value == "17"
    assert profile.metadata["jdk_version"].status == "inferred"


def test_non_android_directory_does_not_fail_or_modify(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("hello", encoding="utf-8")
    profile = discover_project_profile(tmp_path)
    assert profile.is_android_project is False
    assert profile.build_dsl == "unknown"
    assert profile.metadata["compile_sdk"].status == "unknown"
    assert (tmp_path / "README.md").read_text(encoding="utf-8") == "hello"
