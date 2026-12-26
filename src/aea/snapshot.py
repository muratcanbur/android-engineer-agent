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


# Repository config must not be able to change how diffs are printed.
_SAFE_CONFIG = ("-c", "core.quotePath=false", "-c", "diff.suppressBlankEmpty=false")


def _git(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> bytes:
    res = subprocess.run(
        ["git", *_SAFE_CONFIG, *args],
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


_HUNK_RE = re.compile(rb"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _split_z(raw: bytes) -> list[str]:
    return [os.fsdecode(item) for item in raw.split(b"\x00") if item]


def _parse_patch(patch: bytes, sections: list[str]) -> tuple[str, dict[str, list[tuple[int, str]]]]:
    """Return (readable diff, added lines by file) for a `diff-tree -p` patch.

    `sections` names the file of each `diff --git` section in order. Hunk sizes are counted, so
    file content can never be mistaken for a diff header.
    """
    added: dict[str, list[tuple[int, str]]] = {}
    chunks: list[list[bytes]] = []
    old_left = new_left = line_no = 0
    for raw in patch.split(b"\n"):
        if old_left or new_left:
            chunks[-1].append(raw)
            if raw.startswith(b"+"):
                text = raw[1:].decode("utf-8", errors="replace")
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
        # git refuses to exclude .aea in a pathspec when .gitignore already ignores it.
        ignored = subprocess.run(
            ["git", "check-ignore", "-q", "--no-index", ".aea"],
            cwd=worktree_path,
            capture_output=True,
            check=False,
        )
        if ignored.returncode == 0:
            _git(["add", "-A", "--", "."], cwd=worktree_path, env=env)
            if head_check.returncode == 0:
                # Undo edits to .aea files that are tracked despite being ignored.
                _git(["reset", "-q", "HEAD", "--", ".aea"], cwd=worktree_path, env=env)
        else:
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

    # 2. Diff base_sha against canonical tree (independent of the real index, diff config and
    #    .gitattributes)
    diff = diff_trees(worktree_path, base_sha, tree_sha)
    #    The tree holds .aea files only if they are committed, and those would be delivered, so
    #    changes to them are reported like any other.
    renamed = list(diff.renamed)
    changed = list(diff.changed)
    deleted = list(diff.deleted)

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

    return ChangeSnapshot(
        base_sha=base_sha,
        repo_identity=repo_identity,
        worktree_path=str(worktree_path),
        changed_files=tuple(sorted(set(changed))),
        deleted_files=tuple(sorted(set(deleted))),
        renamed_files=tuple(sorted(set(renamed))),
        untracked_files=tuple(sorted(set(untracked))),
        diff_text=diff.diff_text,
        added_lines=diff.added_lines,
        tree_sha=tree_sha,
        candidate_hash=tree_sha,
    )


def repository_root(path: Path) -> Path:
    top = _git(["rev-parse", "--show-toplevel"], cwd=path)
    return Path(os.fsdecode(top).rstrip("\n"))


def resolve_base(repo: Path, ref: str | None = None) -> tuple[str, str, bool]:
    """Return (name, commit, is_fallback) to compare the current work with.

    This is where the branch left `ref` or the default branch, so that committed work counts too.
    Without a default branch it falls back to HEAD.
    """

    def commit_of(name: str) -> str | None:
        try:
            raw = _git(
                ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}"],
                cwd=repo,
            )
        except SnapshotError:
            return None
        return raw.decode().strip()

    remote_default = subprocess.run(
        ["git", "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    names = [ref] if ref else [remote_default, "origin/main", "origin/master", "main", "master"]
    for name in filter(None, names):
        commit = commit_of(name)
        if commit is None:
            continue
        try:
            merge_base = _git(["merge-base", commit, "HEAD"], cwd=repo).decode().strip()
        except SnapshotError as exc:
            raise SnapshotError(
                f"No common commit with '{name}'. In a shallow clone, fetch more history."
            ) from exc
        return name, merge_base, False
    if ref:
        raise SnapshotError(f"Unknown base '{ref}'.")
    return "HEAD", resolve_git_identity(repo)[0], True


def capture_uncommitted(worktree_path: Path) -> ChangeSnapshot:
    """Snapshot everything not yet committed in the repository (for gates run outside a run)."""
    root = repository_root(worktree_path)
    base_sha, repo_identity = resolve_git_identity(root)
    return capture_snapshot(root, base_sha, repo_identity)


def diff_branch_history(worktree_path: Path, base_sha: str) -> list[tuple[str, TreeDiff]]:
    """Diff every commit since base_sha against it, as (commit, diff).

    A file that was committed and later removed is gone from the candidate but would still be
    delivered as part of the branch.
    """
    commits = _git(["rev-list", f"{base_sha}..HEAD"], cwd=worktree_path).decode().split()
    return [(sha, diff_trees(worktree_path, base_sha, sha)) for sha in commits]
