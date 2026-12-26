"""Canonical, immutable run-scoped change snapshot capture."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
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
    tree_sha: str = ""


AddedLines = dict[str, list[tuple[int, str]]]

# AEA's own runtime state never belongs to a candidate. `.aea/authority.yaml` is deliberately
# absent: it is policy, so a candidate that touches it must be seen by the authority gate.
_RUNTIME_PATHS = (
    ".aea/runs",
    ".aea/worktrees",
    ".aea/backups",
    ".aea/install-manifest.json",
)

# Repository config must not be able to hide changes from the snapshot.
_SAFE_CONFIG = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.untrackedCache=false",
    "-c",
    "core.splitIndex=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "diff.suppressBlankEmpty=false",
)

_HUNK_RE = re.compile(rb"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _git(
    args: list[str],
    cwd: Path,
    env: dict[str, str] | None = None,
    stdin: bytes | None = None,
) -> bytes:
    res = subprocess.run(
        ["git", *_SAFE_CONFIG, *args],
        cwd=cwd,
        env=env,
        input=stdin,
        capture_output=True,
        check=False,
    )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise SnapshotError(f"git {' '.join(args)} failed (exit {res.returncode}): {err}")
    return res.stdout


def _split_z(raw: bytes) -> list[str]:
    return [os.fsdecode(item) for item in raw.split(b"\x00") if item]


def _join_z(paths: list[str]) -> bytes:
    return b"".join(os.fsencode(p) + b"\x00" for p in paths)


def resolve_git_identity(repo_path: Path) -> tuple[str, str]:
    """Resolve and validate (base_sha, repo_identity) for a git repository."""
    base_sha = _git(["rev-parse", "--verify", "HEAD^{commit}"], cwd=repo_path).decode().strip()
    common_dir = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=repo_path)
    repo_identity = common_dir.decode().strip()
    return base_sha, repo_identity


def _is_runtime_path(rel_path: str) -> bool:
    return any(rel_path == p or rel_path.startswith(p + "/") for p in _RUNTIME_PATHS)


def _exists_as_file(root: Path, rel_path: str) -> bool:
    """True for a regular file or symlink at rel_path that is not reached through a symlink."""
    full = root / rel_path
    if not os.path.lexists(full) or (full.is_dir() and not full.is_symlink()):
        return False
    return not any((root / parent).is_symlink() for parent in Path(rel_path).parents)


@contextmanager
def _candidate_tree(
    root: Path,
    base_sha: str,
    persist_objects: bool,
) -> Iterator[tuple[str, dict[str, str]]]:
    """Write the worktree content as a git tree, yielding (tree_sha, git_env).

    A throwaway index seeded from base_sha is used, so nothing recorded in the real index
    (staged content, assume-unchanged or skip-worktree flags) can diverge from what is on disk.
    Objects go to a throwaway store unless persist_objects is set.
    """
    with tempfile.TemporaryDirectory(prefix="aea-snapshot-") as tmp:
        env = dict(os.environ)
        env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")
        if not persist_objects:
            objects = Path(tmp) / "objects"
            objects.mkdir()
            real = _git(
                ["rev-parse", "--path-format=absolute", "--git-path", "objects"], cwd=root
            )
            alternates = [os.fsdecode(real).rstrip("\n")]
            if env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES"):
                alternates.append(env["GIT_ALTERNATE_OBJECT_DIRECTORIES"])
            env["GIT_OBJECT_DIRECTORY"] = str(objects)
            env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = os.pathsep.join(alternates)

        _git(["read-tree", base_sha], cwd=root, env=env)
        excludes = [f":(top,exclude,literal){p}" for p in _RUNTIME_PATHS]
        _git(["add", "-A", "--sparse", "--", ".", *excludes], cwd=root, env=env)

        # Ignored files are skipped by `add -A`, but ones that were force-added or committed
        # on the run branch are part of the candidate.
        in_candidate = set(_split_z(_git(["ls-files", "-z"], cwd=root, env=env)))
        tracked = set(_split_z(_git(["ls-files", "-z"], cwd=root)))
        tracked |= set(
            _split_z(_git(["ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD"], cwd=root))
        )
        forced = [
            p
            for p in sorted(tracked - in_candidate)
            if not _is_runtime_path(p) and _exists_as_file(root, p)
        ]
        if forced:
            _git(
                ["update-index", "--add", "--replace", "-z", "--stdin"],
                cwd=root,
                env=env,
                stdin=_join_z(forced),
            )

        # A sparse checkout leaves files out of the worktree on purpose; they are not deletions.
        tagged = _split_z(_git(["ls-files", "-t", "-z"], cwd=root))
        sparse = [
            t[2:] for t in tagged if t.startswith("S ") and not os.path.lexists(root / t[2:])
        ]
        if sparse:
            _git(
                [
                    "--literal-pathspecs",
                    "reset",
                    "-q",
                    base_sha,
                    "--pathspec-from-file=-",
                    "--pathspec-file-nul",
                ],
                cwd=root,
                env=env,
                stdin=_join_z(sparse),
            )

        tree_sha = _git(["write-tree"], cwd=root, env=env).decode().strip()
        yield tree_sha, env


def _parse_patch(patch: bytes, sections: list[str]) -> tuple[str, AddedLines]:
    """Return (readable diff, added lines by file) for a `diff-tree -p` patch.

    `sections` names the file of each `diff --git` section in order. Hunk sizes are counted, so
    file content can never be mistaken for a diff header.
    """
    added: AddedLines = {}
    chunks: list[list[bytes]] = []
    old_left = new_left = line_no = 0
    for raw in patch.split(b"\n"):
        if old_left or new_left:
            chunks[-1].append(raw)
            if raw.startswith(b"+"):
                text = raw[1:].decode("utf-8", errors="replace").replace("\x00", "")
                added[sections[len(chunks) - 1]].append((line_no, text))
                line_no += 1
                new_left -= 1
            elif raw.startswith(b"-"):
                old_left -= 1
            elif not raw.startswith(b"\\"):
                raise SnapshotError("Unexpected line in git patch output.")
            continue
        if raw.startswith(b"diff --git "):
            if len(chunks) >= len(sections):
                raise SnapshotError("Git patch output lists more files than expected.")
            added.setdefault(sections[len(chunks)], [])
            chunks.append([])
        elif match := _HUNK_RE.match(raw):
            old_left = int(match.group(1) or 1)
            line_no = int(match.group(2))
            new_left = int(match.group(3) or 1)
        if chunks:
            chunks[-1].append(raw)
    if old_left or new_left or len(chunks) != len(sections):
        raise SnapshotError("Git patch output is incomplete.")

    readable: list[str] = []
    for chunk in chunks:
        if any(b"\x00" in line for line in chunk):
            header = [ln for ln in chunk[:8] if b"\x00" not in ln and not ln.startswith(b"@@")]
            chunk = [*header, b"Binary content changed (not shown)."]
        readable.extend(line.decode("utf-8", errors="replace") for line in chunk)
    return "\n".join(readable).strip("\n"), added


@dataclass(frozen=True)
class TreeDiff:
    changed: tuple[str, ...]
    deleted: tuple[str, ...]
    renamed: tuple[tuple[str, str], ...]
    diff_text: str
    added_lines: dict[str, tuple[tuple[int, str], ...]]


def diff_trees(root: Path, old: str, new: str, env: dict[str, str] | None = None) -> TreeDiff:
    """Diff two commits/trees, ignoring repository diff config and .gitattributes."""
    common = ["diff-tree", "-r", "-M", "-O/dev/null", "--ignore-submodules=none"]
    raw = _split_z(_git([*common, "--raw", "-z", old, new], cwd=root, env=env))

    changed: set[str] = set()
    deleted: set[str] = set()
    renamed: set[tuple[str, str]] = set()
    sections: list[str] = []
    i = 0
    while i < len(raw):
        status = raw[i].rsplit(" ", 1)[-1]
        path = raw[i + 1]
        i += 2
        if status.startswith("R"):
            renamed.add((path, raw[i]))
            path = raw[i]
            i += 1
        changed.add(path)
        if status == "D":
            deleted.add(path)
        # A type change (e.g. file -> symlink) is printed as a deletion plus a creation.
        sections.extend([path, path] if status == "T" else [path])

    patch = _git(
        [
            *common,
            "-p",
            "-U0",
            "--inter-hunk-context=0",
            "--text",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--submodule=short",
            "--src-prefix=a/",
            "--dst-prefix=b/",
            old,
            new,
        ],
        cwd=root,
        env=env,
    )
    diff_text, added = _parse_patch(patch, sections)
    return TreeDiff(
        changed=tuple(sorted(changed)),
        deleted=tuple(sorted(deleted)),
        renamed=tuple(sorted(renamed)),
        diff_text=diff_text,
        added_lines={k: tuple(v) for k, v in added.items() if k not in deleted},
    )


def capture_snapshot(
    worktree_path: Path,
    base_sha: str,
    repo_identity: str = "",
    persist_objects: bool = False,
) -> ChangeSnapshot:
    """Capture an immutable snapshot of all changes relative to base_sha.

    The worktree content is written as a git tree; paths, diff, added lines and candidate hash
    are all derived from that one tree, which is also what delivery commits. Fails closed on any
    git error.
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

    top = _git(["rev-parse", "--show-toplevel"], cwd=worktree_path)
    root = Path(os.fsdecode(top).rstrip("\n"))
    with _candidate_tree(root, base_sha, persist_objects) as (tree_sha, env):
        diff = diff_trees(root, base_sha, tree_sha, env=env)

    others = _split_z(_git(["ls-files", "-z", "--others", "--exclude-standard"], cwd=root))
    candidate_hash = hashlib.sha256(f"{base_sha}\x00{tree_sha}".encode()).hexdigest()
    return ChangeSnapshot(
        base_sha=base_sha,
        repo_identity=repo_identity,
        worktree_path=str(worktree_path),
        changed_files=diff.changed,
        deleted_files=diff.deleted,
        renamed_files=diff.renamed,
        untracked_files=tuple(sorted(set(others) & set(diff.changed))),
        diff_text=diff.diff_text,
        added_lines=diff.added_lines,
        candidate_hash=candidate_hash,
        tree_sha=tree_sha,
    )


def capture_uncommitted(worktree_path: Path) -> ChangeSnapshot:
    """Snapshot everything not yet committed (used when gates run outside a run)."""
    base_sha, repo_identity = resolve_git_identity(worktree_path)
    return capture_snapshot(worktree_path, base_sha, repo_identity)
