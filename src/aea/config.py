"""Project settings from .aea/config.toml.

They are read from the commit a change is compared with, so a change cannot alter its own checks.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = ".aea/config.toml"
_TASK_RE = re.compile(r":?[A-Za-z0-9_.-]+(?::[A-Za-z0-9_.-]+)*")
_VARIANT_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")


class ConfigError(ValueError):
    """Raised when .aea/config.toml is invalid; checks must not guess what was meant."""


@dataclass(frozen=True)
class ProjectConfig:
    project_path: str = ""  # folder with the Gradle project, if not the repository root
    variants: tuple[str, ...] = ()  # preferred build variants
    extra_tasks: tuple[str, ...] = ()  # Gradle tasks to run in addition
    timeout_minutes: int | None = None  # for the Gradle call


def parse_config(text: str) -> ProjectConfig:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{CONFIG_PATH} is not valid TOML: {exc}") from exc
    section = data.pop("verify", {})
    if data or not isinstance(section, dict):
        raise ConfigError(f"{CONFIG_PATH} may only contain a [verify] table.")

    def names(key: str, pattern: re.Pattern[str]) -> tuple[str, ...]:
        value = section.pop(key, [])
        if not isinstance(value, list) or not all(
            isinstance(v, str) and pattern.fullmatch(v) and not v.startswith("-") for v in value
        ):
            raise ConfigError(f"{CONFIG_PATH}: '{key}' must be a list of names.")
        return tuple(value)

    variants = names("variants", _VARIANT_RE)
    extra_tasks = names("extra_tasks", _TASK_RE)
    project_path = section.pop("project_path", "")
    if not isinstance(project_path, str):
        raise ConfigError(f"{CONFIG_PATH}: 'project_path' must be a folder.")
    timeout = section.pop("timeout_minutes", None)
    if timeout is not None and (type(timeout) is not int or not 1 <= timeout <= 240):
        raise ConfigError(f"{CONFIG_PATH}: 'timeout_minutes' must be between 1 and 240.")
    if section:
        raise ConfigError(f"{CONFIG_PATH}: unknown setting(s): {', '.join(sorted(section))}.")
    return ProjectConfig(project_path, variants, extra_tasks, timeout)


def read_at_commit(repo: Path, commit: str, path: str) -> bytes | None:
    """Return a file as of a commit, or None if it does not exist there."""

    def git(*args: str) -> bytes:
        res = subprocess.run(["git", *args], cwd=repo, capture_output=True, check=False)
        if res.returncode != 0:
            detail = res.stderr.decode("utf-8", errors="replace").strip()
            raise ConfigError(f"Cannot read {path} at {commit}: {detail}")
        return res.stdout

    if not git("ls-tree", "--full-tree", commit, "--", path):
        return None
    return git("cat-file", "blob", f"{commit}:{path}")


def load_config(repo: Path, commit: str) -> ProjectConfig:
    raw = read_at_commit(repo, commit, CONFIG_PATH)
    if raw is None:
        return ProjectConfig()
    try:
        return parse_config(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{CONFIG_PATH} is not valid UTF-8.") from exc
