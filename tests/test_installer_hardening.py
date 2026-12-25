"""Regression tests for non-destructive install, merge, uninstall, and wheel packaging (#12)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from aea.installer import install_suite, uninstall_suite


def test_dry_run_merge_and_uninstall_preserve_user_content(tmp_path: Path) -> None:
    project = tmp_path / "android-app"
    project.mkdir()
    (project / "AGENTS.md").write_text(
        "# My Existing Project Rules\nKeep this!\n",
        encoding="utf-8",
    )
    (project / ".claude").mkdir()
    (project / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"allow": ["Bash(git status)"]}}),
        encoding="utf-8",
    )

    # Dry-run detects conflicts without writing
    dry = install_suite("all", scope="project", project_dir=project, dry_run=True)
    assert dry["dry_run"] is True
    assert str(project / "AGENTS.md") in dry["conflicts"]
    assert not (project / ".aea" / "install-manifest.json").exists()

    # on_conflict="fail" aborts cleanly
    with pytest.raises(FileExistsError):
        install_suite("all", scope="project", project_dir=project, on_conflict="fail")

    # Default merge preserves user content and wraps AEA section
    res = install_suite("all", scope="project", project_dir=project, on_conflict="merge")
    assert res["installed_count"] > 0
    agents_text = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "# My Existing Project Rules" in agents_text
    assert "<!-- BEGIN AEA -->" in agents_text

    claude_settings = json.loads(
        (project / ".claude" / "settings.json").read_text(encoding="utf-8")
    )
    assert claude_settings["permissions"]["allow"] == ["Bash(git status)"]
    assert "PreToolUse" in claude_settings["hooks"]

    # Repeat install is idempotent (no duplicate markers)
    install_suite("all", scope="project", project_dir=project, on_conflict="merge")
    assert (project / "AGENTS.md").read_text(encoding="utf-8").count("<!-- BEGIN AEA -->") == 1

    # User modifies a managed skill -> uninstall preserves modified file, strips AEA from AGENTS.md
    skill_file = project / ".agents" / "skills" / "kotlin" / "SKILL.md"
    skill_file.write_text("# User customized kotlin skill\n", encoding="utf-8")

    un = uninstall_suite(scope="project", project_dir=project)
    assert str(skill_file) in un["preserved"]
    assert skill_file.exists()
    assert str(project / "AGENTS.md") in un["unmerged"]
    remaining_agents = (project / "AGENTS.md").read_text(encoding="utf-8")
    assert "# My Existing Project Rules" in remaining_agents
    assert "<!-- BEGIN AEA -->" not in remaining_agents
