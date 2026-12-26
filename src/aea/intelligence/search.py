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
COVERAGE_LIMITS = (
    "Regex-based line-level parser; multi-line signatures, local/anonymous declarations, "
    "and KSP/kapt-generated symbols are not resolved (partial coverage)."
)

_MODIFIERS_RE = re.compile(
    r"^\s*(?:(?:public|private|internal|protected|open|abstract|sealed|data|enum|"
    r"value|inline|noinline|crossinline|operator|infix|tailrec|external|expect|"
    r"actual|const|lateinit|suspend|override|final|static|synchronized|native|"
    r"strictfp|transient|volatile|annotation|inner)\s+)*"
)
_KT_TYPE_OR_PROP_RE = re.compile(
    r"^(?:(?:fun\s+)?(?:class|interface|object|typealias|val|var))\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_KT_COMPANION_RE = re.compile(r"^companion\s+object(?:\s+([A-Za-z_][A-Za-z0-9_]*))?")
_KT_FUN_RE = re.compile(
    r"^fun\s+"
    r"(?:<[^<>]*(?:<[^<>]*>[^<>]*)*>\s*)?"  # optional generic params
    r"(?:[A-Za-z_][A-Za-z0-9_?.]*(?:<[^<>]*(?:<[^<>]*>[^<>]*)*>)?\s*\.\s*)?"  # optional receiver
    r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(|<|$)"
)
_JAVA_TYPE_RE = re.compile(
    r"^(?:@interface|class|interface|enum|record)\s+([A-Za-z_][A-Za-z0-9_]*)"
)
_JAVA_METHOD_RE = re.compile(
    r"^(?:<[^<>]*(?:<[^<>]*>[^<>]*)*>\s+)?"
    r"[A-Za-z_][A-Za-z0-9_.$]*(?:<[^<>]*(?:<[^<>]*>[^<>]*)*>)?(?:\[\])*\s+"
    r"([A-Za-z_][A-Za-z0-9_]*)\s*\("
)
_JAVA_KEYWORDS = {
    "if",
    "for",
    "while",
    "switch",
    "catch",
    "return",
    "new",
    "throw",
    "assert",
    "synchronized",
}


def _extract_declaration(line: str, suffix: str) -> tuple[str, str] | None:
    """Extract (symbol_name, kind) from a single Kotlin or Java declaration line."""
    stripped = line.strip()
    if not stripped or stripped.startswith(("//", "/*", "*", "import ", "package ")):
        return None
    rest = _MODIFIERS_RE.sub("", stripped)
    if suffix == ".kt":
        m_comp = _KT_COMPANION_RE.match(rest)
        if m_comp:
            return (m_comp.group(1) or "Companion"), "companion_object"
        m_fun = _KT_FUN_RE.match(rest)
        if m_fun:
            return m_fun.group(1), "function"
        m_type = _KT_TYPE_OR_PROP_RE.match(rest)
        if m_type:
            kw = rest.split(None, 1)[0]
            return m_type.group(1), kw
        return None

    if suffix == ".java":
        m_jtype = _JAVA_TYPE_RE.match(rest)
        if m_jtype:
            kw = rest.split(None, 1)[0].lstrip("@")
            return m_jtype.group(1), kw
        m_jmeth = _JAVA_METHOD_RE.match(rest)
        if m_jmeth and m_jmeth.group(1) not in _JAVA_KEYWORDS:
            return m_jmeth.group(1), "method"
    return None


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
            extracted = _extract_declaration(line, path.suffix)
            if extracted:
                sym, kind = extracted
                ann_ok = (ann_token is None) or pending_ann or (ann_token in stripped)
                query_ok = (query is None) or (query.lower() in sym.lower())
                if ann_ok and query_ok:
                    results.append(
                        {
                            "file": rel,
                            "line": idx,
                            "symbol": sym,
                            "kind": kind,
                            "signature": stripped,
                            "parser_mode": "regex_partial",
                            "partial": True,
                        }
                    )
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
        extracted = _extract_declaration(line, target.suffix)
        if extracted:
            sym, kind = extracted
            declarations.append(
                {"line": idx, "symbol": sym, "kind": kind, "signature": line.strip()}
            )
    return {
        "file": target.relative_to(root).as_posix(),
        "line_count": len(lines),
        "coverage": "partial",
        "parser_mode": "regex_partial",
        "coverage_limits": COVERAGE_LIMITS,
        "declarations": declarations,
    }
