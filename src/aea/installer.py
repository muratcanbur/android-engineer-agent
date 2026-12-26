"""Non-destructive project/global installer with conflict detection, merge, and uninstall."""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from aea.adapters import TARGETS, default_suite_dir, export_target
from aea.adapters.codex import _merge_codex_config
from aea.paths import is_within_root

_BEGIN_MARKER = "<!-- BEGIN AEA -->"
_END_MARKER = "<!-- END AEA -->"
_MERGE_MD_NAMES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md"}


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _manifest_path(scope: str, project_dir: Path, home_dir: Path) -> Path:
    if scope == "project":
        return project_dir / ".aea" / "install-manifest.json"
    return home_dir / ".aea" / "install-manifest.json"


def _load_manifest(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"managed_files": {}, "merged_files": []}
    return json.loads(path.read_text(encoding="utf-8"))


def _save_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _merge_markdown(existing: str, aea_content: str) -> str:
    block = f"{_BEGIN_MARKER}\n{aea_content.strip()}\n{_END_MARKER}\n"
    pattern = re.compile(
        rf"{re.escape(_BEGIN_MARKER)}.*?{re.escape(_END_MARKER)}\n?",
        re.DOTALL,
    )
    if pattern.search(existing):
        return pattern.sub(block, existing)
    if not existing or existing.endswith("\n\n"):
        sep = ""
    elif existing.endswith("\n"):
        sep = "\n"
    else:
        sep = "\n\n"
    return existing + sep + block


def _strip_aea_markdown(existing: str) -> str:
    pattern = re.compile(
        rf"\n*{re.escape(_BEGIN_MARKER)}.*?{re.escape(_END_MARKER)}\n?",
        re.DOTALL,
    )
    return pattern.sub("", existing).strip() + ("\n" if existing.strip() else "")


def _merge_claude_settings(existing_text: str, new_text: str) -> str:
    existing = json.loads(existing_text) if existing_text.strip() else {}
    incoming = json.loads(new_text)
    hooks = existing.setdefault("hooks", {})
    pre = hooks.setdefault("PreToolUse", [])
    for entry in incoming.get("hooks", {}).get("PreToolUse", []):
        if entry not in pre:
            pre.append(entry)
    return json.dumps(existing, indent=2) + "\n"


def _stage_export_bytes(
    targets: tuple[str, ...],
    scope: str,
    project_dir: Path,
    home_dir: Path,
    suite: Path,
) -> dict[Path, bytes]:
    mapping: dict[Path, bytes] = {}
    with tempfile.TemporaryDirectory(prefix="aea-stage-") as tmp:
        stage_root = Path(tmp)
        for t in targets:
            if scope == "project":
                dest_root = project_dir
            elif t == "antigravity":
                dest_root = home_dir / ".gemini" / "config" / "plugins" / "android-engineer-agent"
            else:
                dest_root = home_dir

            staged_sub = stage_root / t
            files = export_target(t, staged_sub, suite_dir=suite)
            if scope == "global" and t == "antigravity":
                skills_src = staged_sub / ".agents" / "skills"
                skills_dst = staged_sub / "skills"
                if skills_src.exists():
                    shutil.copytree(skills_src, skills_dst, dirs_exist_ok=True)
                    files.extend(p for p in skills_dst.rglob("*") if p.is_file())

            for f in files:
                rel = f.relative_to(staged_sub)
                mapping[dest_root / rel] = f.read_bytes()

        if scope == "project":
            auth_src = suite / "rules" / "authority.yaml"
            if auth_src.exists():
                mapping[project_dir / ".aea" / "authority.yaml"] = auth_src.read_bytes()
    return mapping


def _validate_destination_path(dest_path: Path, allowed_root: Path) -> None:
    """Reject symlinks and paths escaping allowed_root."""
    root_resolved = allowed_root.resolve()
    try:
        rel = dest_path.relative_to(allowed_root)
    except ValueError as exc:
        raise ValueError(f"Destination {dest_path} is outside allowed root {allowed_root}") from exc

    cur = allowed_root
    if cur.is_symlink():
        raise ValueError(f"Refusing symlink destination root: {cur}")
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing symlink path component during install: {cur}")
    if not is_within_root(dest_path.resolve(), root_resolved):
        raise ValueError(f"Destination {dest_path} resolves outside {allowed_root}")


def _ensure_dirs_tracked(target_dir: Path, created_dirs: list[Path]) -> None:
    """Create missing parent directories while recording each newly created dir for rollback."""
    missing: list[Path] = []
    cur = target_dir
    while not cur.exists():
        missing.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for d in reversed(missing):
        d.mkdir(exist_ok=True)
        if d not in created_dirs:
            created_dirs.append(d)


def install_suite(
    target: str,
    scope: str = "project",
    project_dir: Path | None = None,
    home_dir: Path | None = None,
    suite_dir: Path | None = None,
    dry_run: bool = False,
    on_conflict: str = "merge",
) -> dict[str, Any]:
    """Install exported agent suite safely with preflight, merge, rollback, and manifest."""
    if scope not in ("project", "global"):
        raise ValueError(f"Unknown scope '{scope}'; expected 'project' or 'global'.")
    if on_conflict not in ("merge", "fail", "overwrite"):
        raise ValueError(f"Unknown on_conflict '{on_conflict}'.")

    suite = suite_dir or default_suite_dir()
    targets = TARGETS if target == "all" else (target,)
    proj = (project_dir or Path.cwd()).resolve()
    home = (home_dir or Path.home()).resolve()
    allowed_root = proj if scope == "project" else home

    manifest_file = _manifest_path(scope, proj, home)
    _validate_destination_path(manifest_file, allowed_root)
    manifest = _load_manifest(manifest_file)
    managed: dict[str, str] = dict(manifest.get("managed_files", {}))
    merged: list[str] = list(manifest.get("merged_files", []))

    planned = _stage_export_bytes(targets, scope, proj, home, suite)
    for dest_path in planned:
        _validate_destination_path(dest_path, allowed_root)

    conflicts: list[str] = []
    for dest_path in planned:
        key = str(dest_path)
        if dest_path.exists():
            if key in managed:
                if _sha256_file(dest_path) != managed[key]:
                    conflicts.append(key)
            elif key not in merged:
                conflicts.append(key)

    if dry_run:
        return {
            "dry_run": True,
            "planned_count": len(planned),
            "conflicts": conflicts,
        }

    if conflicts and on_conflict == "fail":
        raise FileExistsError(f"Install conflicts detected: {conflicts}")

    # Compute exact write operations before mutating any file on disk.
    write_ops: list[tuple[Path, bytes, str]] = []  # (dest_path, bytes, 'managed'|'merged')
    preserved: list[str] = []
    for dest_path, content in planned.items():
        key = str(dest_path)
        if dest_path.exists():
            if on_conflict == "overwrite":
                write_ops.append((dest_path, content, "managed"))
                continue

            # on_conflict == "merge"
            if key in managed:
                if _sha256_file(dest_path) == managed[key]:
                    write_ops.append((dest_path, content, "managed"))
                else:
                    preserved.append(key)
                continue

            if dest_path.name in _MERGE_MD_NAMES:
                merged_text = _merge_markdown(
                    dest_path.read_text(encoding="utf-8"),
                    content.decode("utf-8"),
                )
                write_ops.append((dest_path, merged_text.encode("utf-8"), "merged"))
            elif dest_path.name == "settings.json" and dest_path.parent.name == ".claude":
                merged_json = _merge_claude_settings(
                    dest_path.read_text(encoding="utf-8"),
                    content.decode("utf-8"),
                )
                write_ops.append((dest_path, merged_json.encode("utf-8"), "merged"))
            elif dest_path.name == "config.toml" and dest_path.parent.name == ".codex":
                merged_toml = _merge_codex_config(dest_path.read_text(encoding="utf-8"))
                write_ops.append((dest_path, merged_toml.encode("utf-8"), "merged"))
            else:
                preserved.append(key)
            continue

        write_ops.append((dest_path, content, "managed"))

    backups: dict[Path, bytes] = {}
    created_files: list[Path] = []
    created_dirs: list[Path] = []
    written: list[str] = []

    if manifest_file.exists():
        backups[manifest_file] = manifest_file.read_bytes()
    else:
        created_files.append(manifest_file)

    try:
        for dest_path, data, mode in write_ops:
            key = str(dest_path)
            _ensure_dirs_tracked(dest_path.parent, created_dirs)
            if dest_path.exists():
                if dest_path not in backups:
                    backups[dest_path] = dest_path.read_bytes()
            elif dest_path not in created_files:
                created_files.append(dest_path)

            dest_path.write_bytes(data)
            if mode == "merged":
                if key not in merged:
                    merged.append(key)
                managed.pop(key, None)
            else:
                managed[key] = _sha256_file(dest_path)
            written.append(key)

        _ensure_dirs_tracked(manifest_file.parent, created_dirs)
        _save_manifest(manifest_file, {"managed_files": managed, "merged_files": merged})
    except Exception:
        for f in reversed(created_files):
            f.unlink(missing_ok=True)
        for orig_path, orig_bytes in backups.items():
            orig_path.parent.mkdir(parents=True, exist_ok=True)
            orig_path.write_bytes(orig_bytes)
        for d in reversed(created_dirs):
            if d.exists():
                with contextlib.suppress(OSError):
                    d.rmdir()
        raise

    return {
        "dry_run": False,
        "installed_count": len(written),
        "conflicts": conflicts,
        "preserved": preserved,
        "manifest": str(manifest_file),
    }


def uninstall_suite(
    scope: str = "project",
    project_dir: Path | None = None,
    home_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Safely uninstall AEA-managed files while preserving user-modified files."""
    proj = (project_dir or Path.cwd()).resolve()
    home = (home_dir or Path.home()).resolve()
    manifest_file = _manifest_path(scope, proj, home)
    if not manifest_file.exists():
        return {"removed": [], "unmerged": [], "preserved": []}

    manifest = _load_manifest(manifest_file)
    managed: dict[str, str] = dict(manifest.get("managed_files", {}))
    merged: list[str] = list(manifest.get("merged_files", []))

    removed: list[str] = []
    unmerged: list[str] = []
    preserved: list[str] = []

    for path_str, expected_hash in managed.items():
        p = Path(path_str)
        if not p.exists():
            continue
        if _sha256_file(p) == expected_hash:
            p.unlink()
            removed.append(path_str)
        else:
            preserved.append(path_str)

    for path_str in merged:
        p = Path(path_str)
        if not p.exists():
            continue
        if p.name in _MERGE_MD_NAMES:
            cleaned = _strip_aea_markdown(p.read_text(encoding="utf-8"))
            p.write_text(cleaned, encoding="utf-8")
            unmerged.append(path_str)
        else:
            preserved.append(path_str)

    manifest_file.unlink(missing_ok=True)
    return {"removed": removed, "unmerged": unmerged, "preserved": preserved}
