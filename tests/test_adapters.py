"""Tests for multi-platform exporters and project/global installers."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

from aea.adapters import default_suite_dir, export_target
from aea.installer import install_suite


def test_export_all_platforms(tmp_path: Path) -> None:
    suite = default_suite_dir()
    files = export_target("all", tmp_path, suite_dir=suite)
    assert len(files) > 20

    # Antigravity
    assert (tmp_path / "antigravity" / "GEMINI.md").exists()
    assert (tmp_path / "antigravity" / "plugin.json").exists()
    skill_path = tmp_path / "antigravity" / ".agents" / "skills" / "android-engineer" / "SKILL.md"
    assert skill_path.exists()
    assert (tmp_path / "antigravity" / "agents" / "aea-reviewer.md").exists()

    # Claude Code
    assert (tmp_path / "claude" / "CLAUDE.md").exists()
    assert (tmp_path / "claude" / ".claude" / "skills" / "kotlin" / "SKILL.md").exists()
    assert (tmp_path / "claude" / ".claude" / "agents" / "aea-reviewer.md").exists()
    settings = json.loads((tmp_path / "claude" / ".claude" / "settings.json").read_text())
    assert "PreToolUse" in settings["hooks"]

    # Codex
    assert (tmp_path / "codex" / "AGENTS.md").exists()
    codex_config = tomllib.loads((tmp_path / "codex" / ".codex" / "config.toml").read_text())
    assert codex_config == {"approval_policy": "on-request"}
    assert (tmp_path / "codex" / ".agents" / "skills" / "jetpack-compose" / "SKILL.md").exists()


def test_install_project_and_global(tmp_path: Path) -> None:
    project = tmp_path / "my-android-app"
    project.mkdir()
    res_proj = install_suite("all", scope="project", project_dir=project)
    assert res_proj["installed_count"] > 0
    assert (project / ".aea" / "authority.yaml").exists()
    assert (project / "AGENTS.md").exists()
    assert (project / "CLAUDE.md").exists()
    assert (project / "GEMINI.md").exists()

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    res_glob = install_suite("all", scope="global", home_dir=fake_home)
    assert res_glob["installed_count"] > 0
    assert (
        fake_home / ".gemini" / "config" / "plugins" / "android-engineer-agent" / "plugin.json"
    ).exists()
    assert (fake_home / ".claude" / "agents" / "aea-reviewer.md").exists()
    assert (fake_home / ".codex" / "config.toml").exists()
