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


def test_merge_preserves_unmanaged_files_and_edited_managed_files(tmp_path: Path) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    custom_skill = project / ".agents" / "skills" / "kotlin" / "SKILL.md"
    custom_skill.parent.mkdir(parents=True)
    custom_skill.write_text("# My Custom Unmanaged Skill\n", encoding="utf-8")

    custom_policy = project / ".aea" / "authority.yaml"
    custom_policy.parent.mkdir(parents=True)
    custom_policy.write_text("forbidden: ['*.jks']\napproval_required: []\nallowed: ['src/**']\n")

    install_suite("all", scope="project", project_dir=project, on_conflict="merge")

    # Pre-existing unmanaged files MUST NOT be overwritten
    assert custom_skill.read_text(encoding="utf-8") == "# My Custom Unmanaged Skill\n"
    assert "forbidden: ['*.jks']" in custom_policy.read_text(encoding="utf-8")

    # Edit a managed file and re-run merge (upgrade) -> edited managed file MUST be preserved
    managed_agent = project / ".claude" / "agents" / "aea-reviewer.md"
    assert managed_agent.is_file()
    managed_agent.write_text("# User Edited Reviewer Agent\n", encoding="utf-8")
    install_suite("all", scope="project", project_dir=project, on_conflict="merge")
    assert managed_agent.read_text(encoding="utf-8") == "# User Edited Reviewer Agent\n"

    # Uninstall MUST NOT delete pre-existing unmanaged files or edited managed files
    uninstall_suite(scope="project", project_dir=project)
    assert custom_skill.read_text(encoding="utf-8") == "# My Custom Unmanaged Skill\n"
    assert "forbidden: ['*.jks']" in custom_policy.read_text(encoding="utf-8")
    assert managed_agent.read_text(encoding="utf-8") == "# User Edited Reviewer Agent\n"


def test_install_blocks_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    project = tmp_path / "proj"
    project.mkdir()
    (project / ".claude").symlink_to(outside)

    with pytest.raises(ValueError, match="symlink|escape|outside"):
        install_suite("claude", scope="project", project_dir=project, on_conflict="merge")

    assert list(outside.iterdir()) == []
    assert not (project / ".aea" / "install-manifest.json").exists()


def test_interrupted_install_rolls_back_to_pre_install_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "proj"
    project.mkdir()
    (project / "AGENTS.md").write_text("# Original Agents\n", encoding="utf-8")

    import aea.installer as installer_mod

    orig_write = Path.write_bytes
    write_count = 0

    def failing_write(self: Path, data: bytes) -> int:
        nonlocal write_count
        write_count += 1
        if write_count == 5:
            raise OSError("Simulated mid-install disk error")
        return orig_write(self, data)

    monkeypatch.setattr(Path, "write_bytes", failing_write)

    with pytest.raises(OSError, match="Simulated mid-install disk error"):
        installer_mod.install_suite(
            "all", scope="project", project_dir=project, on_conflict="merge"
        )

    monkeypatch.undo()
    # Pre-existing AGENTS.md restored, no orphan manifest or partial .agents/skills left behind
    assert (project / "AGENTS.md").read_text(encoding="utf-8") == "# Original Agents\n"
    assert not (project / ".aea" / "install-manifest.json").exists()
    assert not (project / ".agents").exists()

