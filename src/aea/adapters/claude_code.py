"""Claude Code exporter (.claude/skills, .claude/agents, .claude/settings.json, CLAUDE.md)."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path


def _copy_tree(src: Path, dst: Path) -> list[Path]:
    written: list[Path] = []
    if not src.exists():
        return written
    for item in sorted(src.rglob("*")):
        if item.is_file():
            rel = item.relative_to(src)
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)
            written.append(target)
    return written


def _build_claude_md(suite_dir: Path) -> str:
    rules_dir = suite_dir / "rules"
    sections = [
        "# Android Engineer Agent (Claude Code)",
        "",
        "Use the `android-engineer` skill for changes to the app. For an isolated, recorded run",
        "with enforced checks, use `python3 -m aea` as described in its `references/aea-runs.md`.",
        "",
    ]
    for md in sorted(rules_dir.glob("*.md")):
        sections.append(md.read_text(encoding="utf-8").strip())
        sections.append("")
    return "\n".join(sections)


def export_claude_code(
    suite_dir: Path, output_dir: Path, skills_only: bool = False
) -> list[Path]:
    """Export canonical suite to Claude Code layout."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    written.extend(_copy_tree(suite_dir / "skills", output_dir / ".claude" / "skills"))
    if skills_only:
        return written
    written.extend(_copy_tree(suite_dir / "agents", output_dir / ".claude" / "agents"))

    claude_md = output_dir / "CLAUDE.md"
    claude_md.write_text(_build_claude_md(suite_dir), encoding="utf-8")
    written.append(claude_md)

    settings_path = output_dir / ".claude" / "settings.json"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings = {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Edit|Write|MultiEdit|NotebookEdit",
                    "hooks": [
                        {
                            "type": "command",
                            # -P: a file named aea.py in the project must not replace the hook.
                            "command": (
                                f"{shlex.quote(sys.executable)} -P -m aea hook pre-tool-use"
                            ),
                        }
                    ],
                }
            ]
        }
    }
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    written.append(settings_path)
    return written
