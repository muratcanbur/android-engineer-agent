"""Tests for project-aware security, manifest, dependency, lint, and convention scanners (#29)."""

from __future__ import annotations

from pathlib import Path

from aea.snapshot import ChangeSnapshot
from aea.verification.scanners import run_project_scanners


def _snap(
    root: Path,
    changed: tuple[str, ...] = (),
    added_lines: dict[str, tuple[tuple[int, str], ...]] | None = None,
) -> ChangeSnapshot:
    return ChangeSnapshot(
        base_sha="base",
        repo_identity="/repo/.git",
        worktree_path=str(root),
        changed_files=changed,
        deleted_files=(),
        renamed_files=(),
        untracked_files=(),
        diff_text="",
        added_lines=added_lines or {},
        candidate_hash="cand-scan",
    )


def test_clean_candidate_passes(tmp_path: Path) -> None:
    (tmp_path / "app" / "src" / "main").mkdir(parents=True)
    (tmp_path / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        '<manifest><application android:allowBackup="false"/></manifest>\n',
        encoding="utf-8",
    )
    (tmp_path / "app" / "build.gradle.kts").write_text(
        'repositories { maven("https://repo.maven.apache.org") }\n',
        encoding="utf-8",
    )
    snap = _snap(tmp_path, changed=("app/src/main/AndroidManifest.xml", "app/build.gradle.kts"))
    report = run_project_scanners(tmp_path, snapshot=snap)
    assert report.passed is True
    assert report.blocking_findings == []
    assert report.coverage_gaps == []


def test_negative_manifest_secret_baseline_and_detekt_gap(tmp_path: Path) -> None:
    (tmp_path / "detekt.yml").write_text("build:\n  maxIssues: 0\n", encoding="utf-8")
    (tmp_path / "app" / "src" / "main").mkdir(parents=True)
    (tmp_path / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        '<manifest><application android:usesCleartextTraffic="true"/></manifest>\n',
        encoding="utf-8",
    )
    (tmp_path / "app" / "build.gradle.kts").write_text(
        'repositories { maven("http://insecure.example.com") }\n',
        encoding="utf-8",
    )
    (tmp_path / "app" / "lint-baseline.xml").write_text("<issues/>\n", encoding="utf-8")

    snap = _snap(
        tmp_path,
        changed=(
            "app/src/main/AndroidManifest.xml",
            "app/build.gradle.kts",
            "app/lint-baseline.xml",
        ),
        added_lines={"app/FooTest.kt": ((10, "@Ignore"),)},
    )
    report = run_project_scanners(tmp_path, snapshot=snap)
    assert report.passed is False
    rules = {f.rule for f in report.blocking_findings}
    assert "manifest.cleartext_traffic" in rules
    assert "dependency.insecure_http_repo" in rules
    assert "conventions.baseline_tamper" in rules
    assert "conventions.no_ignored_tests" in rules
    assert any("detekt" in g for g in report.coverage_gaps)


def test_justified_exception_and_lint_detekt_reports(tmp_path: Path) -> None:
    (tmp_path / "detekt.yml").write_text("build:\n  maxIssues: 0\n", encoding="utf-8")
    (tmp_path / "app" / "src" / "main").mkdir(parents=True)
    (tmp_path / "app" / "src" / "main" / "AndroidManifest.xml").write_text(
        '<manifest><application android:usesCleartextTraffic="true"/></manifest>\n',
        encoding="utf-8",
    )
    (tmp_path / "lint.xml").write_text(
        '<issues><issue id="MissingPermission" severity="Error" message="Missing perm">'
        '<location file="app/Foo.kt" line="12"/></issue></issues>',
        encoding="utf-8",
    )
    (tmp_path / "detekt.xml").write_text(
        '<checkstyle><file name="app/Foo.kt">'
        '<error line="5" severity="error" message="MagicNumber" source="detekt.MagicNumber"/>'
        "</file></checkstyle>",
        encoding="utf-8",
    )

    snap = _snap(tmp_path, changed=("app/src/main/AndroidManifest.xml",))
    report = run_project_scanners(
        tmp_path,
        snapshot=snap,
        lint_report_paths=["lint.xml"],
        detekt_report_paths=["detekt.xml"],
        exceptions={
            "manifest.cleartext_traffic": "Local mock server test build only",
            "lint.MissingPermission": "Checked at runtime",
            "detekt.detekt.MagicNumber": "Protocol constant",
        },
    )
    assert report.passed is True
    assert len(report.exempted_findings) == 3
    assert report.coverage_gaps == []
