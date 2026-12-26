"""Tests for dynamic Android verification plan generation (#18)."""

from __future__ import annotations

from pathlib import Path

from aea.intelligence.impact import ImpactReport
from aea.verification.planner import build_verification_plan

REPO_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_APP = REPO_ROOT / "evals" / "fixtures" / "sample-app"


def test_sample_app_full_and_module_scoped_plans() -> None:
    full_plan = build_verification_plan(SAMPLE_APP)
    full_tasks = [t.task for t in full_plan.tasks]
    assert ":app:assembleDebug" in full_tasks
    assert ":app:testDebugUnitTest" in full_tasks
    assert ":app:lintDebug" in full_tasks
    assert ":core:data:compileKotlin" in full_tasks
    assert ":core:data:test" in full_tasks
    assert full_plan.blocked is False

    scoped_impact = ImpactReport(
        candidate_hash="cand-1",
        base_sha="sha-1",
        scope="module_scoped",
        directly_affected_modules=[":app"],
        all_affected_modules=[":app"],
    )
    scoped_plan = build_verification_plan(SAMPLE_APP, impact=scoped_impact)
    scoped_tasks = [t.task for t in scoped_plan.tasks]
    assert ":app:testDebugUnitTest" in scoped_tasks
    assert ":core:data:test" not in scoped_tasks


def test_flavored_project_variant_selection_and_blocking(tmp_path: Path) -> None:
    (tmp_path / "settings.gradle.kts").write_text('include(":app")\n', encoding="utf-8")
    (tmp_path / "detekt.yml").write_text("build:\n  maxIssues: 0\n", encoding="utf-8")
    (tmp_path / "spotless.gradle.kts").write_text("// spotless\n", encoding="utf-8")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "build.gradle.kts").write_text(
        """
plugins { id("com.android.application") }
android {
    flavorDimensions += "tier"
    productFlavors {
        create("free") { dimension = "tier" }
        create("pro") { dimension = "tier" }
    }
}
""",
        encoding="utf-8",
    )

    plan = build_verification_plan(tmp_path, target_variants=["proDebug"])
    task_names = [t.task for t in plan.tasks]
    assert ":app:assembleProDebug" in task_names
    assert ":app:testProDebugUnitTest" in task_names
    assert ":app:lintProDebug" in task_names
    assert "detekt" in task_names
    assert "spotlessCheck" in task_names
    assert plan.blocked is False

    # Missing variant blocks unless exempted
    blocked_plan = build_verification_plan(tmp_path, target_variants=["enterpriseDebug"])
    assert blocked_plan.blocked is True
    assert "enterpriseDebug" in (blocked_plan.block_reason or "")

    exempted_plan = build_verification_plan(
        tmp_path,
        target_variants=["enterpriseDebug"],
        exemptions=["enterpriseDebug"],
    )
    assert exempted_plan.blocked is False
