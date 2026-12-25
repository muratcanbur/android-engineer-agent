"""Project-level and global user-level installer for Antigravity, Claude Code, and Codex."""

from __future__ import annotations

import shutil
from pathlib import Path

from aea.adapters import TARGETS, default_suite_dir, export_target


def install_suite(
    target: str,
    scope: str = "project",
    project_dir: Path | None = None,
    home_dir: Path | None = None,
    suite_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Install exported agent suite into a project repository or global user directories."""
    suite = suite_dir or default_suite_dir()
    targets = TARGETS if target == "all" else (target,)
    installed: dict[str, list[str]] = {}

    if scope == "project":
        dest = (project_dir or Path.cwd()).resolve()
        for t in targets:
            files = export_target(t, dest, suite_dir=suite)
            installed[t] = [str(p) for p in files]
        # Also copy canonical authority.yaml to .aea/authority.yaml for local gates
        aea_dir = dest / ".aea"
        aea_dir.mkdir(parents=True, exist_ok=True)
        auth_src = suite / "rules" / "authority.yaml"
        if auth_src.exists():
            auth_dst = aea_dir / "authority.yaml"
            shutil.copy2(auth_src, auth_dst)
            installed.setdefault("core", []).append(str(auth_dst))
        return installed

    if scope == "global":
        home = (home_dir or Path.home()).resolve()
        for t in targets:
            if t == "antigravity":
                dest = home / ".gemini" / "config" / "plugins" / "android-engineer-agent"
                files = export_target("antigravity", dest, suite_dir=suite)
                # Mirror .agents/skills to top-level skills/ for Antigravity plugin format
                skills_src = dest / ".agents" / "skills"
                skills_dst = dest / "skills"
                if skills_src.exists():
                    shutil.copytree(skills_src, skills_dst, dirs_exist_ok=True)
                installed[t] = [str(p) for p in files]
            elif t == "claude":
                dest = home
                files = export_target("claude", dest, suite_dir=suite)
                installed[t] = [str(p) for p in files]
            elif t == "codex":
                dest = home
                files = export_target("codex", dest, suite_dir=suite)
                installed[t] = [str(p) for p in files]
        return installed

    raise ValueError(f"Unknown scope '{scope}'; expected 'project' or 'global'.")
