"""Read-only Kotlin/Java/XML code symbol, reference, and outline discovery."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from aea.paths import is_within_root, normalize_rel_path

_IGNORED_DIRS = {
    ".git",
    ".gradle",
    ".idea",
    "build",
    ".cxx",
    ".kotlin",
    "node_modules",
    "__pycache__",
}

_CODE_EXTS = {".kt", ".java", ".xml"}
_DECL_RE = re.compile(
    r"^\s*(?:(?:public|private|internal|protected|open|abstract|sealed|data|enum|suspend|override)\s+)*"
    r"(?:class|interface|object|fun|val|var)\s+([A-Za-z_][A-Za-z0-9_]*)"
)


def _iter_code_files(root: Path, path_prefix: str | None = None) -> list[Path]:
    files: list[Path] = []
    norm_prefix = normalize_rel_path(path_prefix, allow_dot=True) if path_prefix else None
    if norm_prefix == ".":
        norm_prefix = None
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in _CODE_EXTS:
            continue
        if not is_within_root(path, root):
            continue
        rel = path.relative_to(root)
        if any(part in _IGNORED_DIRS for part in rel.parts):
            continue
        rel_str = rel.as_posix()
        if norm_prefix and not (
            rel_str == norm_prefix or rel_str.startswith(norm_prefix.rstrip("/") + "/")
        ):
            continue
        files.append(path)
    return files


def find_symbols(
    project_root: Path,
    annotation: str | None = None,
    query: str | None = None,
    path_prefix: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Find Kotlin/Java declarations optionally filtered by annotation or name query."""
    root = project_root.resolve()
    results: list[dict[str, Any]] = []
    ann_token = f"@{annotation.lstrip('@')}" if annotation else None

    for path in _iter_code_files(root, path_prefix):
        if path.suffix not in (".kt", ".java"):
            continue
        rel = path.relative_to(root).as_posix()
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue

        pending_ann = False
        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if ann_token and ann_token in stripped:
                pending_ann = True
            m = _DECL_RE.match(line)
            if m:
                sym = m.group(1)
                ann_ok = (ann_token is None) or pending_ann or (ann_token in stripped)
                query_ok = (query is None) or (query.lower() in sym.lower())
                if ann_ok and query_ok:
                    results.append({"file": rel, "line": idx, "symbol": sym, "signature": stripped})
                    if len(results) >= limit:
                        return results
                pending_ann = False
            elif stripped and not stripped.startswith("@") and not stripped.startswith("//"):
                pending_ann = False
    return results


def find_references(
    project_root: Path,
    query: str,
    path_prefix: str | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Find textual occurrences of query across project code files."""
    if not query:
        return []
    root = project_root.resolve()
    results: list[dict[str, Any]] = []
    for path in _iter_code_files(root, path_prefix):
        rel = path.relative_to(root).as_posix()
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for idx, line in enumerate(lines, start=1):
            if query in line:
                results.append({"file": rel, "line": idx, "text": line.strip()})
                if len(results) >= limit:
                    return results
    return results


def code_outline(project_root: Path, rel_path: str) -> dict[str, Any]:
    """Return top-level/member declarations of a file inside project_root."""
    root = project_root.resolve()
    target = (root / rel_path).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Path '{rel_path}' escapes project root.")
    if not target.is_file():
        raise FileNotFoundError(f"File not found: {rel_path}")

    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    declarations: list[dict[str, Any]] = []
    for idx, line in enumerate(lines, start=1):
        m = _DECL_RE.match(line)
        if m:
            declarations.append({"line": idx, "symbol": m.group(1), "signature": line.strip()})
    return {
        "file": target.relative_to(root).as_posix(),
        "line_count": len(lines),
        "declarations": declarations,
    }
