"""Load the tasks and build the workspaces that agents work in."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
FIXTURE = ROOT / "fixture"
CASES = ROOT / "cases"
GENERATED = ("build", ".gradle", ".kotlin", ".git")


@dataclass(frozen=True)
class Case:
    id: str
    category: str
    prompt: str
    gradle_tasks: tuple[str, ...]
    hidden_tests: tuple[str, ...]
    path: Path


def load_cases(only: list[str] | None = None, root: Path = CASES) -> list[Case]:
    cases = []
    for file in sorted(root.glob("*/case.yaml")):
        data = yaml.safe_load(file.read_text(encoding="utf-8"))
        cases.append(
            Case(
                id=data["id"],
                category=data["category"],
                prompt=data["prompt"].strip(),
                gradle_tasks=tuple(data["gradle_tasks"]),
                hidden_tests=tuple(data["hidden_tests"]),
                path=file.parent,
            )
        )
    if only:
        unknown = set(only) - {c.id for c in cases}
        if unknown:
            raise ValueError(f"Unknown case(s): {', '.join(sorted(unknown))}")
        cases = [c for c in cases if c.id in only]
    return cases


def git(cwd: Path, *args: str) -> str:
    # No user or system settings: hooks or signing there must not affect a run.
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    )
    return done.stdout


def overlay(source: Path, target: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, target, dirs_exist_ok=True)


def write_start(case: Case, target: Path) -> None:
    """Write the files an agent starts from."""
    shutil.copytree(FIXTURE, target, ignore=shutil.ignore_patterns(*GENERATED))
    overlay(case.path / "start", target)


def make_workspace(case: Case, target: Path) -> None:
    """Build the project an agent starts from, as a git repository with one commit."""
    write_start(case, target)
    git(target, "init", "-q", "-b", "main")
    git(target, "config", "user.name", "Field Notes")
    git(target, "config", "user.email", "team@fieldnotes.invalid")
    git(target, "add", "-A")
    git(target, "commit", "-q", "-m", "Field Notes")


def make_plugin(target: Path, repo: Path = REPO) -> None:
    """Copy only the skills, so an agent cannot find the hidden tests next to them."""
    shutil.copytree(repo / "suite" / "skills", target / "skills")
    manifest = {"name": "android-engineer", "version": "0.0.0", "skills": "./skills/"}
    (target / ".claude-plugin").mkdir()
    (target / ".claude-plugin" / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")


def tree_hash(*roots: Path) -> str:
    digest = hashlib.sha256()
    for root in roots:
        for path in sorted(p for p in root.rglob("*") if p.is_file()):
            relative = path.relative_to(root)
            if set(relative.parts) & {*GENERATED, "__pycache__"}:
                continue
            digest.update(f"{relative.as_posix()}\0".encode())
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()[:16]
