"""Regression tests for release workflow pinning, tag validation, and packaging (#58)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_release_and_ci_workflows_pin_actions_by_commit_sha() -> None:
    sha_ref_re = re.compile(r"^[^@]+@[0-9a-f]{40}$")
    for wf_name in ("release.yml", "ci.yml"):
        wf_path = REPO_ROOT / ".github" / "workflows" / wf_name
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        for job in data.get("jobs", {}).values():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses:
                    assert sha_ref_re.match(uses), (
                        f"Workflow {wf_name} action '{uses}' must be pinned to a 40-char commit SHA"
                    )


def test_release_workflow_has_tag_trigger_and_version_validation() -> None:
    rel_text = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    data = yaml.safe_load(rel_text)
    on_cfg = data.get("on") or data.get(True)
    assert "push" in on_cfg and "tags" in on_cfg["push"]
    assert "workflow_dispatch" in on_cfg
    assert "pyproject.toml" in rel_text
    assert "environment: release" in rel_text


def test_readme_reflects_verified_capabilities_and_limitations() -> None:
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "20-task" not in readme
    assert "Verification & Readiness" in readme
    assert "NOT VERIFIED" in readme or "not executed" in readme.lower()


def test_wheel_sdist_build_and_clean_install_smoke(tmp_path: Path) -> None:
    uv_bin = shutil.which("uv")
    if not uv_bin:
        pytest.skip("uv not installed")

    dist_dir = tmp_path / "dist"
    build_proc = subprocess.run(
        [uv_bin, "build", "--out-dir", str(dist_dir)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    assert build_proc.returncode == 0, build_proc.stderr
    wheels = list(dist_dir.glob("*.whl"))
    sdists = list(dist_dir.glob("*.tar.gz"))
    assert len(wheels) == 1
    assert len(sdists) == 1

    venv_dir = tmp_path / "clean-venv"
    subprocess.run([uv_bin, "venv", str(venv_dir)], check=True, capture_output=True)
    venv_py = venv_dir / "bin" / "python"
    subprocess.run(
        [uv_bin, "pip", "install", "--python", str(venv_py), str(wheels[0])],
        check=True,
        capture_output=True,
    )
    export_out = tmp_path / "exported"
    exp_proc = subprocess.run(
        [str(venv_dir / "bin" / "aea"), "export", "--target", "all", "--output", str(export_out)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert exp_proc.returncode == 0, exp_proc.stderr
    assert (export_out / "claude" / "CLAUDE.md").is_file()
    assert (export_out / "codex" / "AGENTS.md").is_file()
    assert (export_out / "antigravity" / "GEMINI.md").is_file()
