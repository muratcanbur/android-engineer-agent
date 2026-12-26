"""Adapter contract fixtures, deterministic export, and safe upgrade/uninstall tests (#34)."""

from __future__ import annotations

import hashlib
from pathlib import Path

from aea.adapters import TARGETS, default_suite_dir, export_target
from aea.installer import install_suite, uninstall_suite


def _tree_hashes(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def test_exports_are_deterministic_and_match_canonical_suite(tmp_path: Path) -> None:
    suite = default_suite_dir()
    canonical_skills = {p.parent.name for p in (suite / "skills").glob("*/SKILL.md")}
    canonical_workflows = {p.name for p in (suite / "workflows").glob("*.md")}
    assert len(canonical_skills) == 13
    assert len(canonical_workflows) == 6

    d1 = tmp_path / "exp1"
    d2 = tmp_path / "exp2"
    export_target("all", d1)
    export_target("all", d2)
    assert _tree_hashes(d1) == _tree_hashes(d2)

    for target in TARGETS:
        tdir = d1 / target
        assert tdir.is_dir()
        skills_root = (
            tdir / ".claude" / "skills" if target == "claude" else tdir / ".agents" / "skills"
        )
        exported_skills = {p.parent.name for p in skills_root.glob("*/SKILL.md")}
        assert exported_skills == canonical_skills


def test_safe_upgrade_and_uninstall_preserves_user_files(tmp_path: Path) -> None:
    proj = tmp_path / "android-proj"
    proj.mkdir()
    user_file = proj / "README.md"
    user_file.write_text("# My App\n", encoding="utf-8")
    (proj / "CLAUDE.md").write_text("# User Custom Rules\n", encoding="utf-8")

    # Initial install
    install_suite(target="all", scope="project", project_dir=proj, on_conflict="merge")
    assert "User Custom Rules" in (proj / "CLAUDE.md").read_text(encoding="utf-8")

    # Upgrade (second install) preserves user custom rules
    install_suite(target="all", scope="project", project_dir=proj, on_conflict="merge")
    assert "User Custom Rules" in (proj / "CLAUDE.md").read_text(encoding="utf-8")

    # Uninstall removes AEA-managed files but keeps user README.md
    uninstall_suite(scope="project", project_dir=proj)
    assert user_file.read_text(encoding="utf-8") == "# My App\n"
    assert not (proj / "plugin.json").exists()
