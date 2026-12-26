"""Canonical, immutable run-scoped change snapshot capture."""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from aea.paths import is_internal_aea_path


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
    tree_sha: str = ""
    candidate_hash: str = ""


def _git(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> bytes:
    res = subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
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
    old_rem = 0
    new_rem = 0
    in_hunk = False
    for raw in diff_text.splitlines():
        if in_hunk and current_file is not None:
            if raw.startswith("+"):
                result[current_file].append((line_no, raw[1:]))
                line_no += 1
                new_rem = max(0, new_rem - 1)
            elif raw.startswith("-"):
                old_rem = max(0, old_rem - 1)
            elif raw.startswith(" "):
                line_no += 1
                old_rem = max(0, old_rem - 1)
                new_rem = max(0, new_rem - 1)
            elif raw.startswith("\\"):
                pass
            else:
                in_hunk = False
            if old_rem == 0 and new_rem == 0:
                in_hunk = False
            if in_hunk or raw.startswith(("+", "-", " ", "\\")):
                continue

        if raw.startswith("+++ b/"):
            current_file = raw[6:]
            result.setdefault(current_file, [])
            in_hunk = False
        elif raw.startswith("+++ ") and raw[4:].startswith('"b/'):
            current_file = raw[7:-1]
            result.setdefault(current_file, [])
            in_hunk = False
        elif raw.startswith("@@ "):
            m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", raw)
            if m:
                old_rem = int(m.group(2)) if m.group(2) is not None else 1
                line_no = int(m.group(3))
                new_rem = int(m.group(4)) if m.group(4) is not None else 1
                in_hunk = old_rem > 0 or new_rem > 0
            else:
                m2 = re.search(r"\+(\d+)", raw)
                line_no = int(m2.group(1)) if m2 else 0
                old_rem = 0
                new_rem = 0
                in_hunk = True
        elif raw.startswith("+") and not raw.startswith("+++") and current_file:
            result[current_file].append((line_no, raw[1:]))
            line_no += 1
    return result


def _is_internal_aea_path(rel_path: str) -> bool:
    return is_internal_aea_path(rel_path)


def _build_canonical_tree(worktree_path: Path) -> str:
    """Construct a canonical Git tree from the working tree via a fresh temporary index.

    Ignores the worktree's .git/index (bypassing staged-only content and assume-unchanged),
    preserves file modes and symlinks, and excludes internal .aea state.
    """
    with tempfile.TemporaryDirectory(prefix="aea-index-") as tmp_dir:
        tmp_index = Path(tmp_dir) / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(tmp_index)}
        # Seed from HEAD if a commit exists so tracked files and deletions are accounted for
        head_check = subprocess.run(
            ["git", "rev-parse", "--verify", "HEAD^{commit}"],
            cwd=worktree_path,
            capture_output=True,
            check=False,
        )
        if head_check.returncode == 0:
            _git(["read-tree", "HEAD"], cwd=worktree_path, env=env)
        _git(["add", "-A", "--", ".", ":(exclude).aea"], cwd=worktree_path, env=env)
        return _git(["write-tree"], cwd=worktree_path, env=env).decode().strip()


def capture_snapshot(
    worktree_path: Path,
    base_sha: str,
    repo_identity: str = "",
) -> ChangeSnapshot:
    """Capture an immutable snapshot of all changes relative to base_sha.

    Covers committed, staged, unstaged, untracked, deleted, renamed,
    mode/symlink changes, dot-prefixed, and special/quoted filenames.
    Fails closed on any git error.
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

    # 1. Construct canonical tree from working tree using a temporary index
    tree_sha = _build_canonical_tree(worktree_path)

    # 2. Diff base_sha against canonical tree (independent of real .git/index)
    raw_status = _git(
        ["diff-tree", "-r", "-z", "--name-status", "-M", base_sha, tree_sha],
        cwd=worktree_path,
    )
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

    # 3. Untracked files (including dotfiles, excluding .aea/ internal state)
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

    # 4. Unified diff between base_sha and canonical tree (controlled formatting)
    diff_bytes = _git(
        [
            "-c",
            "diff.noprefix=false",
            "-c",
            "diff.mnemonicPrefix=false",
            "diff",
            "--no-color",
            "--no-ext-diff",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            "-U0",
            base_sha,
            tree_sha,
        ],
        cwd=worktree_path,
    )
    diff_text = diff_bytes.decode("utf-8", errors="replace")
    added_map = _parse_added_lines(diff_text)

    frozen_added = {k: tuple(v) for k, v in added_map.items()}
    return ChangeSnapshot(
        base_sha=base_sha,
        repo_identity=repo_identity,
        worktree_path=str(worktree_path),
        changed_files=tuple(sorted(set(changed))),
        deleted_files=tuple(sorted(set(deleted))),
        renamed_files=tuple(sorted(set(renamed))),
        untracked_files=tuple(sorted(set(untracked))),
        diff_text=diff_text,
        added_lines=frozen_added,
        tree_sha=tree_sha,
        candidate_hash=tree_sha,
    )
