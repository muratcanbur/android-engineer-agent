"""Tests for distribution metadata, license, changelog, and release workflow (#19)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_distribution_metadata_and_release_workflow() -> None:
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == "0.1.0"
    assert pyproject["project"]["license"] == "MIT"
    assert (REPO_ROOT / "LICENSE").is_file()
    changelog = (REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert "[0.1.0]" in changelog

    rel_wf = yaml.safe_load(
        (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    )
    job = rel_wf["jobs"]["build-and-verify"]
    assert "confirm_release" in str(job["if"])
    assert job["environment"] == "release"
