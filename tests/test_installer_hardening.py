"""Regression tests for non-destructive install, merge, uninstall, and wheel packaging (#12)."""

from __future__ import annotations

import hashlib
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


def _seed_user_files(project: Path) -> dict[Path, str]:
    files = {
        project / ".aea" / "authority.yaml": "forbidden: ['legal/**']\n",
        project / ".claude" / "skills" / "kotlin" / "SKILL.md": "USER SKILL\n",
        project / "plugin.json": '{"name": "user"}\n',
        project / ".codex" / "config.toml": 'model = "x"\n',
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return files


def _read_all(files: dict[Path, str]) -> dict[Path, str]:
    return {p: p.read_text(encoding="utf-8") for p in files}


def test_merge_keeps_existing_user_files(tmp_path: Path) -> None:
    files = _seed_user_files(tmp_path)
    res = install_suite("all", project_dir=tmp_path, on_conflict="merge")
    assert _read_all(files) == files
    assert set(res["skipped"]) == {str(p) for p in files}
    uninstall_suite(project_dir=tmp_path)
    assert _read_all(files) == files


def test_overwrite_backs_up_and_uninstall_restores(tmp_path: Path) -> None:
    files = _seed_user_files(tmp_path)
    notes = tmp_path / "CLAUDE.md"
    files[notes] = "# Mine\n"
    notes.write_text(files[notes], encoding="utf-8")

    res = install_suite("all", project_dir=tmp_path, on_conflict="overwrite")
    assert all(p.read_text(encoding="utf-8") != text for p, text in files.items())
    assert {
        Path(p): Path(copy).read_text(encoding="utf-8") for p, copy in res["backups"].items()
    } == files

    install_suite("all", project_dir=tmp_path, on_conflict="merge")  # upgrade in between
    un = uninstall_suite(project_dir=tmp_path)
    assert set(un["restored"]) == {str(p) for p in files}
    assert _read_all(files) == files


def test_reinstall_keeps_edits_made_after_installing(tmp_path: Path) -> None:
    install_suite("claude", project_dir=tmp_path)
    skill = tmp_path / ".claude" / "skills" / "kotlin" / "SKILL.md"
    skill.write_text("EDITED\n", encoding="utf-8")
    notes = tmp_path / "CLAUDE.md"
    notes.write_text(notes.read_text(encoding="utf-8") + "\nMy notes\n", encoding="utf-8")
    settings = tmp_path / ".claude" / "settings.json"
    data = json.loads(settings.read_text(encoding="utf-8"))
    settings.write_text(json.dumps({**data, "model": "x"}), encoding="utf-8")

    res = install_suite("claude", project_dir=tmp_path)
    assert res["skipped"] == [str(skill)]
    assert skill.read_text(encoding="utf-8") == "EDITED\n"
    assert "My notes" in notes.read_text(encoding="utf-8")
    assert json.loads(settings.read_text(encoding="utf-8"))["model"] == "x"

    uninstall_suite(project_dir=tmp_path)
    assert notes.read_text(encoding="utf-8").strip() == "My notes"
    assert json.loads(settings.read_text(encoding="utf-8")) == {"model": "x"}


def test_untouched_files_are_upgraded(tmp_path: Path) -> None:
    install_suite("claude", project_dir=tmp_path)
    manifest_path = tmp_path / ".aea" / "install-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    skill = tmp_path / ".claude" / "skills" / "kotlin" / "SKILL.md"
    current = skill.read_text(encoding="utf-8")
    skill.write_text("OLD VERSION\n", encoding="utf-8")
    manifest["managed_files"][str(skill)] = hashlib.sha256(b"OLD VERSION\n").hexdigest()
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert install_suite("claude", project_dir=tmp_path)["skipped"] == []
    assert skill.read_text(encoding="utf-8") == current


def test_old_hook_is_replaced_and_uninstall_removes_only_ours(tmp_path: Path) -> None:
    mine = {"matcher": "Bash", "hooks": [{"type": "command", "command": "mine"}]}
    old = {
        "matcher": "Edit|Write",
        "hooks": [
            {"type": "command", "command": "python3 -m aea gate authority --check-only"}
        ],
    }
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [mine, old]}}), encoding="utf-8")

    install_suite("claude", project_dir=tmp_path)
    entries = json.loads(settings.read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    assert len(entries) == 2
    assert entries[0] == mine
    assert "hook claude" in entries[1]["hooks"][0]["command"]

    uninstall_suite(project_dir=tmp_path)
    assert json.loads(settings.read_text(encoding="utf-8")) == {"hooks": {"PreToolUse": [mine]}}


def test_unreadable_settings_abort_before_anything_is_written(tmp_path: Path) -> None:
    settings = tmp_path / ".claude" / "settings.json"
    settings.parent.mkdir()
    settings.write_text("{ // comment\n}", encoding="utf-8")
    with pytest.raises(ValueError, match="nothing was installed"):
        install_suite("claude", project_dir=tmp_path)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [settings]


def test_clean_install_and_uninstall_leave_no_files(tmp_path: Path) -> None:
    install_suite("all", project_dir=tmp_path)
    uninstall_suite(project_dir=tmp_path)
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_uninstall_ignores_manifest_entries_outside_the_project(tmp_path: Path) -> None:
    project = tmp_path / "app"
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    manifest = project / ".aea" / "install-manifest.json"
    manifest.parent.mkdir(parents=True)
    digest = hashlib.sha256(b"x").hexdigest()
    entries = {str(outside): digest, f"{project}/../outside.txt": digest}
    manifest.write_text(json.dumps({"managed_files": entries}), encoding="utf-8")
    uninstall_suite(project_dir=project)
    assert outside.exists()
