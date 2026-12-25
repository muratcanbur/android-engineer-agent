"""Canonical, immutable run-scoped change snapshot capture."""

from __future__ import annotations

import hashlib
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class SnapshotError(RuntimeError):
    """Raised when git state or base SHA validation fails (fail-closed)."""


@dataclass(frozen=True)
class ChangeSnapshot:
    base_sha: str
    repo_identity: str
    worktree_path: str
    changed_files: tuple[str, ...]
    deleted_files: tuple[str, ...]
    renamed_files: tuple[tuple[str, str], ...]
    untracked_files: tuple[str, ...]
    diff_text: str
    added_lines: dict[str, tuple[tuple[int, str], ...]] = field(default_factory=dict)
    candidate_hash: str = ""


def _git(args: list[str], cwd: Path) -> bytes:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise SnapshotError(f"git {' '.join(args)} failed (exit {res.returncode}): {err}")
    return res.stdout


def resolve_git_identity(repo_path: Path) -> tuple[str, str]:
    """Resolve and validate (base_sha, repo_identity) for a git repository."""
    base_sha = _git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=repo_path).decode().strip()
    common_dir = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=repo_path)
    repo_identity = common_dir.decode().strip()
    return base_sha, repo_identity


def _parse_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    result: dict[str, list[tuple[int, str]]] = {}
    current_file: str | None = None
    line_no = 0
    for raw in diff_text.splitlines():
        if raw.startswith("+++ b/"):
            current_file = raw[6:]
            result.setdefault(current_file, [])
        elif raw.startswith("+++ ") and raw[4:].startswith('"b/'):
            # Unquote if git quoted anything
            current_file = raw[7:-1]
            result.setdefault(current_file, [])
        elif raw.startswith("@@ "):
            m = re.search(r"\+(\d+)", raw)
            line_no = int(m.group(1)) if m else 0
        elif raw.startswith("+") and not raw.startswith("+++") and current_file:
            result[current_file].append((line_no, raw[1:]))
            line_no += 1
    return result


def _is_internal_aea_path(rel_path: str) -> bool:
    norm = rel_path.lstrip("./")
    return norm == ".aea" or norm.startswith(".aea/")


def capture_snapshot(
    worktree_path: Path,
    base_sha: str,
    repo_identity: str = "",
) -> ChangeSnapshot:
    """Capture an immutable snapshot of all changes relative to base_sha.

    Covers committed, staged, unstaged, untracked, deleted, renamed,
    dot-prefixed, and special/quoted filenames. Fails closed on any git error.
    """
    if not base_sha:
        raise SnapshotError("Missing base_sha; cannot capture change snapshot.")

    # Verify base_sha exists as a valid commit
    _git(["cat-file", "-e", f"{base_sha}^{{commit}}"], cwd=worktree_path)

    if repo_identity:
        current_id = (
            _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=worktree_path)
            .decode()
            .strip()
        )
        if current_id != repo_identity:
            raise SnapshotError(
                f"Repository identity mismatch: expected '{repo_identity}', got '{current_id}'."
            )

    # 1. Tracked changes relative to base_sha (committed + staged + unstaged + deleted + renamed)
    raw_status = _git(["diff", "-z", "--name-status", "-M", base_sha], cwd=worktree_path)
    tokens = [t.decode("utf-8", errors="surrogateescape") for t in raw_status.split(b"\x00") if t]

    changed: list[str] = []
    deleted: list[str] = []
    renamed: list[tuple[str, str]] = []

    i = 0
    while i < len(tokens):
        status = tokens[i]
        i += 1
        if status.startswith(("R", "C")) and i + 1 < len(tokens):
            old_p = tokens[i]
            new_p = tokens[i + 1]
            i += 2
            if not _is_internal_aea_path(old_p) and not _is_internal_aea_path(new_p):
                renamed.append((old_p, new_p))
                changed.append(new_p)
        elif i < len(tokens):
            path = tokens[i]
            i += 1
            if _is_internal_aea_path(path):
                continue
            if status == "D":
                deleted.append(path)
                changed.append(path)
            else:
                changed.append(path)

    # 2. Untracked files (including dotfiles, excluding .aea/ internal state)
    raw_untracked = _git(
        ["ls-files", "-z", "--others", "--exclude-standard"],
        cwd=worktree_path,
    )
    untracked: list[str] = []
    for item in raw_untracked.split(b"\x00"):
        if not item:
            continue
        p = item.decode("utf-8", errors="surrogateescape")
        if _is_internal_aea_path(p):
            continue
        untracked.append(p)
        if p not in changed:
            changed.append(p)

    # 3. Unified diff of tracked files relative to base_sha
    diff_bytes = _git(["diff", "--no-color", "-U0", base_sha], cwd=worktree_path)
    diff_text = diff_bytes.decode("utf-8", errors="replace")
    added_map = _parse_added_lines(diff_text)

    # 4. Include untracked file contents in diff_text and added_map
    extra_diff_parts: list[str] = []
    for u_path in untracked:
        full = worktree_path / u_path
        if full.is_file():
            raw_bytes = full.read_bytes()
            text = raw_bytes.decode("utf-8", errors="replace")
            lines = text.splitlines()
            added_map[u_path] = [(idx + 1, ln) for idx, ln in enumerate(lines)]
            extra_diff_parts.append(f"+++ b/{u_path}")
            extra_diff_parts.extend(f"+{ln}" for ln in lines)

    combined_diff = diff_text
    if extra_diff_parts:
        combined_diff = (diff_text + "\n" + "\n".join(extra_diff_parts)).strip()

    # 5. Deterministic candidate hash across all consumers
    hasher = hashlib.sha256()
    hasher.update(base_sha.encode("utf-8"))
    hasher.update(b"\x00")
    for p in sorted(set(changed)):
        hasher.update(p.encode("utf-8", errors="surrogateescape"))
        hasher.update(b"\x00")
        full = worktree_path / p
        if p in deleted or not full.is_file():
            hasher.update(b"<deleted>")
        else:
            hasher.update(hashlib.sha256(full.read_bytes()).digest())
        hasher.update(b"\x00")

    frozen_added = {k: tuple(v) for k, v in added_map.items()}
    return ChangeSnapshot(
        base_sha=base_sha,
        repo_identity=repo_identity,
        worktree_path=str(worktree_path),
        changed_files=tuple(sorted(set(changed))),
        deleted_files=tuple(sorted(set(deleted))),
        renamed_files=tuple(sorted(set(renamed))),
        untracked_files=tuple(sorted(set(untracked))),
        diff_text=combined_diff,
        added_lines=frozen_added,
        candidate_hash=hasher.hexdigest(),
    )
