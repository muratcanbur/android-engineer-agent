"""Non-destructive project/global installer with conflict detection, merge, and uninstall."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from aea.adapters import TARGETS, default_suite_dir, export_target
from aea.hook import is_aea_hook_entry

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
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    return {
        "managed_files": dict(data.get("managed_files", {})),
        "merged_files": list(data.get("merged_files", [])),
        # Merged files that did not exist before AEA, and copies of user files it replaced.
        "created_files": list(data.get("created_files", [])),
        "backups": dict(data.get("backups", {})),
    }


def _save_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _is_mergeable(path: Path) -> bool:
    return path.name in _MERGE_MD_NAMES or _is_claude_settings(path)


def _is_claude_settings(path: Path) -> bool:
    return path.name == "settings.json" and path.parent.name == ".claude"


_AEA_BLOCK_RE = re.compile(
    rf"{re.escape(_BEGIN_MARKER)}.*?{re.escape(_END_MARKER)}\n?",
    re.DOTALL,
)


def _merge_markdown(existing: str, aea_content: str) -> str:
    block = f"{_BEGIN_MARKER}\n{aea_content.strip()}\n{_END_MARKER}\n"
    if _AEA_BLOCK_RE.search(existing):
        return _AEA_BLOCK_RE.sub(lambda _m: block, existing, count=1)
    if not existing or existing.endswith("\n\n"):
        sep = ""
    elif existing.endswith("\n"):
        sep = "\n"
    else:
        sep = "\n\n"
    return existing + sep + block


def _strip_aea_markdown(existing: str) -> str:
    match = _AEA_BLOCK_RE.search(existing)
    if match is None:
        return existing
    before, after = existing[: match.start()], existing[match.end() :]
    if before.endswith("\n\n"):
        before = before[:-1]  # the blank line added when merging
    return before + after


def _parse_settings(text: str) -> dict[str, Any]:
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict) or not isinstance(data.get("hooks", {}), dict):
        raise ValueError("expected a JSON object with an object under 'hooks'")
    if not isinstance(data.get("hooks", {}).get("PreToolUse", []), list):
        raise ValueError("expected a list under 'hooks.PreToolUse'")
    return data


def _merge_claude_settings(existing_text: str, new_text: str) -> str:
    settings = _parse_settings(existing_text)
    incoming = json.loads(new_text)["hooks"]["PreToolUse"]
    hooks = settings.setdefault("hooks", {})
    kept = [e for e in hooks.get("PreToolUse", []) if not is_aea_hook_entry(e)]
    hooks["PreToolUse"] = [*kept, *incoming]
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def _strip_claude_settings(existing_text: str) -> str:
    settings = _parse_settings(existing_text)
    hooks = settings.get("hooks", {})
    kept = [e for e in hooks.get("PreToolUse", []) if not is_aea_hook_entry(e)]
    if kept:
        hooks["PreToolUse"] = kept
    else:
        hooks.pop("PreToolUse", None)
    if not hooks:
        settings.pop("hooks", None)
    return json.dumps(settings, indent=2, ensure_ascii=False) + "\n"


def _merge(path: Path, existing: str, content: bytes) -> str:
    merge = _merge_claude_settings if _is_claude_settings(path) else _merge_markdown
    try:
        return merge(existing, content.decode("utf-8"))
    except ValueError as exc:
        raise ValueError(f"Cannot merge into '{path}', nothing was installed: {exc}") from exc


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


def install_suite(
    target: str,
    scope: str = "project",
    project_dir: Path | None = None,
    home_dir: Path | None = None,
    suite_dir: Path | None = None,
    dry_run: bool = False,
    on_conflict: str = "merge",
) -> dict[str, Any]:
    """Install the exported suite without losing user content.

    A file is a conflict when it exists and AEA either did not write it or the user has changed
    it since. `merge` keeps such files and reports them as skipped (instruction files and Claude
    settings are merged instead), `overwrite` backs them up first, `fail` installs nothing.
    """
    if scope not in ("project", "global"):
        raise ValueError(f"Unknown scope '{scope}'; expected 'project' or 'global'.")
    if on_conflict not in ("merge", "fail", "overwrite"):
        raise ValueError(f"Unknown on_conflict '{on_conflict}'.")

    suite = suite_dir or default_suite_dir()
    targets = TARGETS if target == "all" else (target,)
    proj = (project_dir or Path.cwd()).resolve()
    home = (home_dir or Path.home()).resolve()

    manifest_file = _manifest_path(scope, proj, home)
    manifest = _load_manifest(manifest_file)
    managed: dict[str, str] = manifest["managed_files"]
    merged: list[str] = manifest["merged_files"]
    created: list[str] = manifest["created_files"]
    backups: dict[str, str] = manifest["backups"]

    planned = _stage_export_bytes(targets, scope, proj, home, suite)

    def is_conflict(path: Path, content: bytes) -> bool:
        key = str(path)
        if not path.exists() or key in merged or path.read_bytes() == content:
            return False
        return managed.get(key) != _sha256_file(path)

    conflicts = [str(p) for p, content in planned.items() if is_conflict(p, content)]

    if dry_run:
        return {
            "dry_run": True,
            "planned_count": len(planned),
            "conflicts": conflicts,
        }

    if conflicts and on_conflict == "fail":
        raise FileExistsError(f"Install conflicts detected: {conflicts}")

    # Work out every result before writing, so that an unreadable file leaves nothing half done.
    writes: dict[Path, bytes] = {}
    to_backup: list[Path] = []
    skipped: list[str] = []
    for dest_path, content in planned.items():
        key = str(dest_path)
        conflict = key in conflicts
        if _is_mergeable(dest_path) and not (conflict and on_conflict == "overwrite"):
            # An untouched file written by an older version is AEA's as a whole.
            ours = managed.get(key) is not None and not conflict
            keep = dest_path.exists() and not ours
            existing = dest_path.read_text(encoding="utf-8") if keep else ""
            writes[dest_path] = _merge(dest_path, existing, content).encode("utf-8")
            if not keep and key not in created:
                created.append(key)
            managed.pop(key, None)
            if key not in merged:
                merged.append(key)
            continue
        if conflict:
            if on_conflict == "merge":
                skipped.append(key)
                continue
            to_backup.append(dest_path)
        writes[dest_path] = content
        managed[key] = hashlib.sha256(content).hexdigest()

    if to_backup:
        root = proj if scope == "project" else home
        stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
        for path in to_backup:
            copy = manifest_file.parent / "backups" / stamp / path.relative_to(root)
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, copy)
            backups[str(path)] = str(copy)

    # Saved first: if a write fails, the backups are still on record.
    _save_manifest(manifest_file, manifest)
    for dest_path, content in writes.items():
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(content)

    return {
        "dry_run": False,
        "installed_count": len(writes),
        "conflicts": conflicts,
        "skipped": skipped,
        "backups": {str(p): backups[str(p)] for p in to_backup},
        "manifest": str(manifest_file),
    }


def uninstall_suite(
    scope: str = "project",
    project_dir: Path | None = None,
    home_dir: Path | None = None,
) -> dict[str, list[str]]:
    """Remove AEA's files and sections, restore backed-up files, keep user-modified ones."""
    proj = (project_dir or Path.cwd()).resolve()
    home = (home_dir or Path.home()).resolve()
    manifest_file = _manifest_path(scope, proj, home)
    result: dict[str, list[str]] = {
        "removed": [],
        "unmerged": [],
        "preserved": [],
        "restored": [],
    }
    if not manifest_file.exists():
        return result

    manifest = _load_manifest(manifest_file)
    root = proj if scope == "project" else home

    for key, expected_hash in manifest["managed_files"].items():
        path = Path(key)
        if not path.is_relative_to(root) or ".." in path.parts or not path.is_file():
            continue
        if _sha256_file(path) != expected_hash:
            result["preserved"].append(key)
            continue
        backup = Path(manifest["backups"].get(key, ""))
        if backup.is_file():
            shutil.copy2(backup, path)
            result["restored"].append(key)
        else:
            path.unlink()
            result["removed"].append(key)

    for key in manifest["merged_files"]:
        path = Path(key)
        if not path.is_relative_to(root) or ".." in path.parts or not path.is_file():
            continue
        strip = _strip_claude_settings if _is_claude_settings(path) else _strip_aea_markdown
        try:
            cleaned = strip(path.read_text(encoding="utf-8"))
        except ValueError:
            result["preserved"].append(key)  # no longer valid JSON; leave it to the user
            continue
        backup = Path(manifest["backups"].get(key, ""))
        if cleaned.strip() in ("", "{}") and backup.is_file():
            shutil.copy2(backup, path)
            result["restored"].append(key)
        elif cleaned.strip() in ("", "{}") and key in manifest["created_files"]:
            path.unlink()
            result["removed"].append(key)
        else:
            path.write_text(cleaned, encoding="utf-8")
            result["unmerged"].append(key)

    manifest_file.unlink(missing_ok=True)
    return result
