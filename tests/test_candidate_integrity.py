"""What is scanned, reviewed and delivered must be one and the same content."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.gates import run_all_gates
from aea.gates.security_gate import run_security_gate
from aea.models import RunState, Stage, TaskSize
from aea.snapshot import capture_snapshot, capture_uncommitted
from aea.workflow import deliver_run, run_dir_for, start_run, submit_stage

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


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_index_flags_cannot_hide_a_change(repo: Path, flag: str) -> None:
    _, wt = start(repo)
    git(wt, "update-index", flag, "src/Other.kt")
    (wt / "src" / "Other.kt").write_text(SECRET, encoding="utf-8")
    assert capture_uncommitted(wt).changed_files == ("src/Other.kt",)
    assert not run_security_gate(wt).passed


def test_ordinary_commits_on_the_run_branch_are_kept(repo: Path) -> None:
    state, wt = start(repo)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    git(wt, "commit", "-am", "step one")
    (wt / "src" / "Main.kt").write_text("fun main() { println(2) }\n", encoding="utf-8")
    through_review(repo, state.run_id)
    deliver_run(repo, state.run_id)
    assert git(wt, "rev-list", "--count", "main..HEAD").strip() == "2"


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


def test_standalone_gates_fail_closed_without_git(
    repo: Path, tmp_path: Path
) -> None:
    (repo / "src" / "Leak.kt").write_text(SECRET, encoding="utf-8")
    assert {r.gate: r.status for r in run_all_gates(repo)}["security"] == "failed"

    plain = tmp_path / "plain"
    plain.mkdir()
    statuses = {r.gate: r.status for r in run_all_gates(plain)}
    assert statuses["authority"] == statuses["security"] == "unavailable"
    assert statuses["conventions"] == "unavailable"


def test_sparse_checkout_is_not_reported_as_deletions(repo: Path) -> None:
    (repo / "docs").mkdir()
    (repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "docs")
    git(repo, "sparse-checkout", "set", "src")
    assert not (repo / "docs").exists()
    (repo / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    assert capture_uncommitted(repo).changed_files == ("src/Main.kt",)


@pytest.mark.parametrize(
    ("name", "content", "gate"),
    [
        ("release.jks", "KEY", "authority"),
        ("src/Leak.kt", SECRET, "security"),
        ("src/Leak.kt", "val a = 1\x00\n" + SECRET, "security"),
    ],
)
def test_secret_left_in_branch_history_blocks_the_run(
    repo: Path, name: str, content: str, gate: str
) -> None:
    git(repo, "config", "diff.external", "true")
    state, wt = start(repo)
    (wt / name).write_text(content, encoding="utf-8")
    git(wt, "add", "-f", name)
    git(wt, "commit", "-m", "wip")
    git(wt, "rm", "-q", name)
    git(wt, "commit", "-m", "remove")
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    _, results = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    assert [r.gate for r in results if not r.passed] == [gate]


def test_policy_committed_on_the_run_branch_is_not_hidden(repo: Path) -> None:
    state, wt = start(repo)
    (wt / ".aea").mkdir(exist_ok=True)
    (wt / ".aea" / "authority.yaml").write_text("allowed: ['*']\n", encoding="utf-8")
    git(wt, "add", "-f", ".aea/authority.yaml")
    git(wt, "commit", "-m", "policy")
    assert capture_snapshot(wt, state.base_sha).changed_files == (".aea/authority.yaml",)
    _, results = submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    assert not {r.gate: r for r in results}["authority"].passed


def test_big_file_threshold_cannot_hide_content(repo: Path) -> None:
    git(repo, "config", "core.bigFileThreshold", "1")
    (repo / "src" / "Main.kt").write_text(SECRET, encoding="utf-8")
    assert run_security_gate(repo).status == "failed"


@pytest.mark.parametrize("ignore", ["", ".aea/\n", ".aea\n"])
def test_run_state_in_the_repository_is_not_part_of_the_candidate(repo: Path, ignore: str) -> None:
    (repo / ".gitignore").write_text(ignore, encoding="utf-8")
    git(repo, "commit", "-am", "ignores", "--allow-empty")
    (repo / ".aea" / "runs").mkdir(parents=True)
    (repo / ".aea" / "runs" / "state.json").write_text("{}", encoding="utf-8")
    (repo / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    assert capture_uncommitted(repo).changed_files == ("src/Main.kt",)


def test_uncommitted_edit_of_a_tracked_but_ignored_policy_is_not_delivered(repo: Path) -> None:
    policy = repo / ".aea" / "authority.yaml"
    policy.parent.mkdir()
    policy.write_text("original\n", encoding="utf-8")
    git(repo, "add", "-f", ".aea/authority.yaml")
    git(repo, "commit", "-m", "policy")
    policy.write_text("edited\n", encoding="utf-8")
    tree = capture_uncommitted(repo).tree_sha
    assert git(repo, "show", f"{tree}:.aea/authority.yaml") == "original\n"
