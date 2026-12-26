"""Antigravity exporter (.agents/, GEMINI.md, plugin.json, agents/)."""

from __future__ import annotations

import json
import shutil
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


def _build_gemini_md(suite_dir: Path) -> str:
    rules_dir = suite_dir / "rules"
    sections = [
        "# Android Engineer Agent (Antigravity Rules)",
        "",
        "Use the `android-engineer` skill for changes to the app. For an isolated, recorded run",
        "with enforced checks, use `python3 -m aea` as described in its `references/aea-runs.md`.",
        "",
    ]
    for md in sorted(rules_dir.glob("*.md")):
        sections.append(md.read_text(encoding="utf-8").strip())
        sections.append("")
    return "\n".join(sections)


def export_antigravity(
    suite_dir: Path, output_dir: Path, skills_only: bool = False
) -> list[Path]:
    """Export canonical suite to Antigravity workspace/plugin layout."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    written.extend(_copy_tree(suite_dir / "skills", output_dir / ".agents" / "skills"))
    if skills_only:
        return written
    written.extend(_copy_tree(suite_dir / "rules", output_dir / ".agents" / "rules"))
    written.extend(_copy_tree(suite_dir / "agents", output_dir / "agents"))

    gemini_md = output_dir / "GEMINI.md"
    gemini_md.write_text(_build_gemini_md(suite_dir), encoding="utf-8")
    written.append(gemini_md)

    plugin_json = output_dir / "plugin.json"
    manifest = {
        "name": "android-engineer-agent",
        "displayName": "Android Engineer Agent",
        "version": "0.1.0",
        "description": (
            "CLI-independent, spec-driven Android engineering workflow with automated gates."
        ),
        "keywords": ["android", "kotlin", "compose", "clean-architecture", "testing"],
        "suggestedPrompts": [
            "Use the android-engineer skill to implement this feature end to end"
        ],
    }
    plugin_json.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    written.append(plugin_json)
    return written
