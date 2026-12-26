"""Platform exporters for Antigravity, Claude Code, and Codex."""

from __future__ import annotations

from pathlib import Path

from aea.adapters.antigravity import export_antigravity
from aea.adapters.claude_code import export_claude_code
from aea.adapters.codex import export_codex

TARGETS = ("antigravity", "claude", "codex")


def default_suite_dir() -> Path:
    """Locate the canonical suite directory (packaged wheel data first, then repo root)."""
    packaged = Path(__file__).resolve().parents[1] / "suite_data"
    if packaged.exists():
        return packaged
    pkg_root = Path(__file__).resolve().parents[2]
    candidate = pkg_root / "suite"
    if candidate.exists():
        return candidate
    cwd_candidate = Path.cwd() / "suite"
    if cwd_candidate.exists():
        return cwd_candidate
    raise FileNotFoundError("Canonical 'suite/' directory not found.")


def export_target(
    target: str,
    output_dir: Path,
    suite_dir: Path | None = None,
    skills_only: bool = False,
) -> list[Path]:
    """Export the suite, or only its skills, to one or all supported platforms."""
    suite = suite_dir or default_suite_dir()
    created: list[Path] = []
    targets = TARGETS if target == "all" else (target,)
    for t in targets:
        dest = output_dir / t if target == "all" else output_dir
        if t == "antigravity":
            created.extend(export_antigravity(suite, dest, skills_only))
        elif t == "claude":
            created.extend(export_claude_code(suite, dest, skills_only))
        elif t == "codex":
            created.extend(export_codex(suite, dest, skills_only))
        else:
            raise ValueError(f"Unknown export target: {t}")
    return created
