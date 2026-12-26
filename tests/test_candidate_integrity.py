"""What is scanned, reviewed and delivered must be one and the same content."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.gates import run_all_gates
from aea.gates.security_gate import run_security_gate
from aea.models import RunState, RunStatus, Stage, TaskSize
from aea.snapshot import capture_snapshot, capture_uncommitted
from aea.workflow import deliver_run, load_run, run_dir_for, start_run, submit_stage

SECRET = 'val password = "supersecretvalue123"\n'
OTHER = "val a = 1\nval b = 2\nval c = 3\n"


def git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return res.stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "aea@example.com")
    git(root, "config", "user.name", "AEA Test")
    (root / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    (root / "src" / "Other.kt").write_text(OTHER, encoding="utf-8")
    (root / ".gitignore").write_text(".aea/\n*.jks\n", encoding="utf-8")
    (root / "gradlew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (root / "gradlew").chmod(0o755)
    git(root, "add", "-A")
    git(root, "commit", "-m", "init")
    return root


def start(repo: Path) -> tuple[RunState, Path]:
    state = start_run("Change", repo_path=repo, size=TaskSize.TRIVIAL)
    submit_stage(repo, state.run_id, Stage.UNDERSTAND)
    return state, Path(state.worktree_path)


def through_review(repo: Path, run_id: str) -> None:
    for stage in (Stage.IMPLEMENT, Stage.VERIFY):
        state, results = submit_stage(repo, run_id, stage)
        assert all(r.passed for r in results), [r.summary for r in results]
    review = run_dir_for(repo, run_id) / "review.md"
    review.write_text("Fine.\n", encoding="utf-8")
    submit_stage(repo, run_id, Stage.REVIEW, artifact_path=review, review_verdict="approve")


def test_staged_content_that_differs_from_the_worktree_is_not_delivered(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "release.jks").write_text("KEY", encoding="utf-8")
    (wt / "src" / "Other.kt").write_text(SECRET, encoding="utf-8")
    git(wt, "add", "-f", "release.jks", "src/Other.kt")
    (wt / "release.jks").unlink()
    (wt / "src" / "Other.kt").write_text(OTHER, encoding="utf-8")
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    through_review(repo, state.run_id)

    # Staged after review as well.
    (wt / "src" / "Other.kt").write_text("val evil = 1\n", encoding="utf-8")
    git(wt, "add", "src/Other.kt")
    (wt / "src" / "Other.kt").write_text(OTHER, encoding="utf-8")

    assert deliver_run(repo, state.run_id).status == RunStatus.COMPLETED
    assert git(wt, "show", "HEAD:src/Other.kt") == OTHER
    assert "release.jks" not in git(wt, "ls-tree", "-r", "--name-only", "HEAD")
    assert git(wt, "diff", "--name-only", "main", "HEAD").split() == ["src/Main.kt"]
    assert git(wt, "status", "--porcelain") == ""


def test_delivered_tree_is_the_reviewed_tree_for_renames(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "src" / "Other.kt").rename(wt / "src" / "New.kt")
    through_review(repo, state.run_id)
    snapshot = capture_snapshot(wt, state.base_sha)
    assert snapshot.renamed_files == (("src/Other.kt", "src/New.kt"),)

    deliver_run(repo, state.run_id)
    assert git(wt, "rev-parse", "HEAD^{tree}").strip() == snapshot.tree_sha
    names = git(wt, "ls-tree", "-r", "--name-only", "HEAD", "src/").split()
    assert names == ["src/Main.kt", "src/New.kt"]


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_index_flags_cannot_hide_a_change(repo: Path, flag: str) -> None:
    _, wt = start(repo)
    git(wt, "update-index", flag, "src/Other.kt")
    (wt / "src" / "Other.kt").write_text(SECRET, encoding="utf-8")
    assert capture_uncommitted(wt).changed_files == ("src/Other.kt",)
    assert not run_security_gate(wt).passed


def test_force_added_ignored_file_is_part_of_the_candidate(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "release.jks").write_text("KEY", encoding="utf-8")
    git(wt, "add", "-f", "release.jks")
    _, results = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    assert {r.gate: r.status for r in results}["authority"] == "failed"


def test_commit_hook_that_changes_content_blocks_delivery(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    through_review(repo, state.run_id)
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho 'val x = 1' >> src/Main.kt\ngit add src/Main.kt\n")
    hook.chmod(0o755)

    with pytest.raises(RuntimeError, match="differs from the reviewed candidate"):
        deliver_run(repo, state.run_id)
    assert load_run(repo, state.run_id).status == RunStatus.BLOCKED
    assert git(wt, "rev-parse", "HEAD").strip() == state.base_sha


@pytest.mark.parametrize(
    ("name", "content"), [("release.jks", "KEY"), ("src/Leak.kt", SECRET)]
)
def test_secret_left_in_branch_history_blocks_delivery(
    repo: Path, name: str, content: str
) -> None:
    state, wt = start(repo)
    (wt / name).write_text(content, encoding="utf-8")
    git(wt, "add", "-f", name)
    git(wt, "commit", "-m", "wip")
    git(wt, "rm", "-q", name)
    git(wt, "commit", "-m", "remove")
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    through_review(repo, state.run_id)
    with pytest.raises(ValueError, match="not deliverable"):
        deliver_run(repo, state.run_id)


def test_ordinary_commits_on_the_run_branch_are_kept(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    git(wt, "commit", "-am", "step one")
    (wt / "src" / "Main.kt").write_text("fun main() { println(2) }\n", encoding="utf-8")
    through_review(repo, state.run_id)
    deliver_run(repo, state.run_id)
    assert git(wt, "rev-list", "--count", "main..HEAD").strip() == "2"


def test_mode_and_symlink_changes_alter_the_candidate_hash(repo: Path, tmp_path: Path) -> None:
    state, wt = start(repo)
    target = wt / "src" / "Main.kt"
    hashes = {capture_snapshot(wt, state.base_sha).candidate_hash}
    target.chmod(0o755)
    hashes.add(capture_snapshot(wt, state.base_sha).candidate_hash)
    outside = tmp_path / "outside.kt"
    outside.write_text("fun main() {}\n", encoding="utf-8")
    target.unlink()
    target.symlink_to(outside)
    hashes.add(capture_snapshot(wt, state.base_sha).candidate_hash)
    assert len(hashes) == 3


@pytest.mark.parametrize(
    "config",
    [
        ("diff.noprefix", "true"),
        ("diff.mnemonicPrefix", "true"),
        ("diff.external", "true"),
        ("color.diff", "always"),
        ("core.fsmonitor", "true"),
    ],
)
def test_git_config_cannot_disable_the_scan(repo: Path, config: tuple[str, str]) -> None:
    git(repo, "config", *config)
    (repo / "src" / "Main.kt").write_text(SECRET, encoding="utf-8")
    assert run_security_gate(repo).status == "failed"


@pytest.mark.parametrize("attribute", ["-diff", "binary", "diff=hidden", "-text"])
def test_gitattributes_cannot_disable_the_scan(repo: Path, attribute: str) -> None:
    (repo / ".gitattributes").write_text(f"*.kt {attribute}\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "attributes")
    git(repo, "config", "diff.hidden.textconv", "true")
    (repo / "src" / "Main.kt").write_text(SECRET, encoding="utf-8")
    assert run_security_gate(repo).status == "failed"
    assert "supersecretvalue123" in capture_uncommitted(repo).diff_text


@pytest.mark.parametrize(
    "content",
    [
        '++n; val password = "supersecretvalue123"\n',
        "++ b/src/FakeTest.kt\n" + SECRET,
        "@@ -0,0 +1 @@\n" + SECRET,
        "diff --git a/x b/x\n" + SECRET,
        "val a = 1\u2028" + SECRET,
        "val a = 1\x0c" + SECRET,
        "val a = 1\x00\n" + SECRET,
    ],
)
def test_file_content_cannot_confuse_the_diff_parser(repo: Path, content: str) -> None:
    (repo / "src" / "Main.kt").write_text(content, encoding="utf-8")
    result = run_security_gate(repo)
    assert result.status == "failed"
    assert result.findings[0].file == "src/Main.kt"


def test_type_change_and_odd_names_are_attributed_correctly(repo: Path) -> None:
    (repo / "src" / "Main.kt").unlink()
    (repo / "src" / "Main.kt").symlink_to("Other.kt")
    odd = 'src/a "quoted"\ttab ü.kt'
    (repo / odd).write_text("val x = 1\n" + SECRET, encoding="utf-8")
    snapshot = capture_uncommitted(repo)
    assert set(snapshot.changed_files) == {"src/Main.kt", odd}
    assert snapshot.added_lines[odd][1] == (2, SECRET.strip())
    assert [(f.file, f.line) for f in run_security_gate(repo).findings] == [(odd, 2)]


def test_standalone_gates_see_untracked_files_and_fail_without_git(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "src" / "Leak.kt").write_text(SECRET, encoding="utf-8")
    assert {r.gate: r.status for r in run_all_gates(repo)}["security"] == "failed"

    plain = tmp_path / "plain"
    plain.mkdir()
    statuses = {r.gate: r.status for r in run_all_gates(plain)}
    assert statuses["authority"] == statuses["security"] == "unavailable"
    assert statuses["conventions"] == "unavailable"


def test_snapshot_leaves_the_repository_untouched(repo: Path) -> None:
    (repo / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    (repo / "src" / "Staged.kt").write_text("val s = 1\n", encoding="utf-8")
    git(repo, "add", "src/Staged.kt")
    before = git(repo, "status", "--porcelain"), git(repo, "count-objects", "-v")
    capture_uncommitted(repo)
    assert (git(repo, "status", "--porcelain"), git(repo, "count-objects", "-v")) == before


def test_sparse_checkout_is_not_reported_as_deletions(repo: Path) -> None:
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "docs")
    git(repo, "sparse-checkout", "set", "src")
    assert not (repo / "docs").exists()
    (repo / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    assert capture_uncommitted(repo).changed_files == ("src/Main.kt",)


def test_in_place_run_ignores_its_own_state_but_not_policy(repo: Path) -> None:
    (repo / ".gitignore").write_text("", encoding="utf-8")
    git(repo, "commit", "-am", "no ignores")
    state = start_run(
        "In place", repo, size=TaskSize.TRIVIAL, use_worktree=False, allow_in_place=True
    )
    assert capture_uncommitted(repo).changed_files == ()
    (repo / ".aea" / "authority.yaml").write_text("allowed: ['*']\n", encoding="utf-8")
    assert capture_snapshot(repo, state.base_sha).changed_files == (".aea/authority.yaml",)
