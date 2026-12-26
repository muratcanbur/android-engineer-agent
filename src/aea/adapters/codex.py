"""Codex exporter (AGENTS.md, .agents/skills/, .codex/config.toml)."""

from __future__ import annotations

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


def _build_agents_md(suite_dir: Path) -> str:
    rules_dir = suite_dir / "rules"
    agents_dir = suite_dir / "agents"
    sections = [
        "# Android Engineer Agent (Codex)",
        "",
        "Follow the spec-driven workflow (`python3 -m aea ...`) and enforce all automated gates.",
        "",
        "## Guardrails & Standards",
        "",
    ]
    for md in sorted(rules_dir.glob("*.md")):
        sections.append(md.read_text(encoding="utf-8").strip())
        sections.append("")

    sections.append("## Agent Roles")
    sections.append("")
    for agent_md in sorted(agents_dir.glob("*.md")):
        sections.append(agent_md.read_text(encoding="utf-8").strip())
        sections.append("")
    return "\n".join(sections)


def export_codex(suite_dir: Path, output_dir: Path) -> list[Path]:
    """Export canonical suite to Codex layout."""
    output_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    written.extend(_copy_tree(suite_dir / "skills", output_dir / ".agents" / "skills"))
    written.extend(_copy_tree(suite_dir / "workflows", output_dir / ".codex" / "workflows"))

    agents_md = output_dir / "AGENTS.md"
    agents_md.write_text(_build_agents_md(suite_dir), encoding="utf-8")
    written.append(agents_md)

    codex_cfg = output_dir / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True, exist_ok=True)
    codex_cfg.write_text(
        # Codex reads AGENTS.md by itself; naming it in model_instructions_file breaks startup.
        'approval_policy = "on-request"\n',
        encoding="utf-8",
    )
    written.append(codex_cfg)
    return written
