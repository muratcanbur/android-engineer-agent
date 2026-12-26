"""Regression tests for component-aware path normalization and .aea exclusions (#36)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.gates.authority_gate import normalize_rel_path
from aea.intelligence.conventions import discover_layered_conventions
from aea.intelligence.impact import _classify_path
from aea.intelligence.search import find_symbols
from aea.models import RunStatus, Stage, TaskSize
from aea.snapshot import _is_internal_aea_path, capture_snapshot
from aea.workflow import deliver_run, run_dir_for, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    (repo / "gradlew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (repo / "gradlew").chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_internal_aea_path_is_component_aware() -> None:
    assert _is_internal_aea_path(".aea")
    assert _is_internal_aea_path("./.aea")
    assert _is_internal_aea_path(".aea/runs/run-1/state.json")
    assert _is_internal_aea_path("./.aea/worktrees/run-1/src/Main.kt")

    # Similarly named project paths must NOT be excluded
    assert not _is_internal_aea_path("aea/Main.kt")
    assert not _is_internal_aea_path(".aeabackup/Main.kt")
    assert not _is_internal_aea_path("src/.aea/Helper.kt")
    assert not _is_internal_aea_path(".aea_notes.md")


def test_in_place_run_works_without_gitignore_and_includes_similar_paths(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    assert not (tmp_path / ".gitignore").exists()

    state = start_run(
        "In-place edit",
        repo_path=tmp_path,
        size=TaskSize.TRIVIAL,
        use_worktree=False,
        allow_in_place=True,
    )
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)

    # Modify project files including similarly named paths
    (tmp_path / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    (tmp_path / "src" / "aea").mkdir(parents=True)
    (tmp_path / "src" / "aea" / "Helper.kt").write_text("fun help() = 1\n", encoding="utf-8")
    (tmp_path / "src" / ".aeabackup").mkdir(parents=True)
    (tmp_path / "src" / ".aeabackup" / "Note.kt").write_text("fun note() = 2\n", encoding="utf-8")

    snap = capture_snapshot(tmp_path, base_sha=state.base_sha, repo_identity=state.repo_identity)
    assert "src/aea/Helper.kt" in snap.changed_files
    assert "src/.aeabackup/Note.kt" in snap.changed_files
    assert not any(p.startswith(".aea/") for p in snap.changed_files)

    state, _ = submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    assert state.status == RunStatus.IN_PROGRESS
    assert state.current_stage == Stage.VERIFY

    state, _ = submit_stage(tmp_path, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    delivered = deliver_run(tmp_path, state.run_id)
    assert delivered.status == RunStatus.COMPLETED

    committed = set(
        subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .splitlines()
    )
    assert "src/aea/Helper.kt" in committed
    assert "src/.aeabackup/Note.kt" in committed
    assert not any(p.startswith(".aea/") for p in committed)


def test_normalize_rel_path_preserves_leading_dots_and_rejects_traversal() -> None:
    assert normalize_rel_path("./.aea/runs/x") == ".aea/runs/x"
    assert normalize_rel_path("./.github/workflows/ci.yml") == ".github/workflows/ci.yml"
    assert normalize_rel_path("src/./Main.kt") == "src/Main.kt"

    for bad in ("", "   ", "/etc/passwd", "../secret", "a/../../secret", "a\x00b", "C:\\x"):
        with pytest.raises(ValueError):
            normalize_rel_path(bad)


def test_intelligence_callers_preserve_leading_dots_and_reject_escapes(tmp_path: Path) -> None:
    (tmp_path / "hidden").mkdir()
    (tmp_path / "hidden" / "Hidden.kt").write_text("class PlainHidden\n", encoding="utf-8")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "DotHidden.kt").write_text("class DotHidden\n", encoding="utf-8")

    # ./\.hidden must NOT match hidden/Hidden.kt
    syms = find_symbols(tmp_path, path_prefix="./.hidden")
    names = {s["symbol"] for s in syms}
    assert names == {"DotHidden"}

    with pytest.raises(ValueError):
        find_symbols(tmp_path, path_prefix="../outside")

    with pytest.raises(ValueError):
        discover_layered_conventions(tmp_path, target_path="../outside")

    # _classify_path must preserve leading dots
    assert _classify_path("./.github/workflows/ci.yml") == "unknown"


def test_intelligence_ignores_symlink_escaping_root(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.kt").write_text("class OutsideSecret\n", encoding="utf-8")
    (outside / "AGENTS.md").write_text("Outside rules\n", encoding="utf-8")

    (repo / "src").mkdir()
    (repo / "src" / "Local.kt").write_text("class LocalClass\n", encoding="utf-8")
    (repo / "src" / "escape_dir").symlink_to(outside)

    syms = find_symbols(repo)
    names = {s["symbol"] for s in syms}
    assert "LocalClass" in names
    assert "OutsideSecret" not in names

    conv = discover_layered_conventions(repo)
    paths = [e.path for e in conv.entries]
    assert not any("escape_dir" in p for p in paths)
