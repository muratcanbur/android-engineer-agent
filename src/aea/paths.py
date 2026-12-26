"""Component-aware relative path normalization and containment checks."""

from __future__ import annotations

import posixpath
import re
from pathlib import Path

_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def normalize_rel_path(raw_path: str, *, allow_dot: bool = False) -> str:
    """Normalize a relative path, preserving leading dots and rejecting unsafe paths."""
    if not isinstance(raw_path, str):
        raise ValueError(f"Invalid path: {raw_path!r}")
    stripped = raw_path.strip()
    if not stripped or "\x00" in raw_path:
        raise ValueError(f"Invalid path: {raw_path!r}")
    replaced = stripped.replace("\\", "/")
    if replaced.startswith("/") or _DRIVE_RE.match(replaced):
        raise ValueError(f"Absolute path not permitted: {raw_path!r}")
    norm = posixpath.normpath(replaced)
    if norm == ".." or norm.startswith("../"):
        raise ValueError(f"Path escape not permitted: {raw_path!r}")
    if norm in ("", "."):
        if allow_dot:
            return "."
        raise ValueError(f"Path escape not permitted: {raw_path!r}")
    return norm


def is_internal_aea_path(rel_path: str) -> bool:
    """Return True only for the top-level .aea metadata directory and its descendants."""
    try:
        norm = normalize_rel_path(rel_path, allow_dot=True)
    except ValueError:
        return False
    return norm == ".aea" or norm.startswith(".aea/")


def is_within_root(path: Path, root: Path) -> bool:
    """Return True if path resolves inside root (rejecting symlink escapes)."""
    try:
        root_resolved = root.resolve()
        path_resolved = path.resolve()
    except OSError:
        return False
    return path_resolved == root_resolved or root_resolved in path_resolved.parents
