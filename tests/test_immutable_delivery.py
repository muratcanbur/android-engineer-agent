"""Regression tests for immutable candidate binding across verify, review, and deliver (#11)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from aea.models import RunStatus, Stage, TaskSize
from aea.workflow import deliver_run, load_run, run_dir_for, start_run, submit_stage


def _init_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "aea@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "AEA Test"], cwd=repo, check=True)
    (repo / "src").mkdir()
    (repo / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    gw = repo / "gradlew"
    gw.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    gw.chmod(0o755)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


def test_post_review_edit_blocks_delivery_and_never_completes(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Edit Main", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)

    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )

    # Post-review modification!
    (wt / "src" / "Main.kt").write_text("fun main() { println(999) }\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Candidate changed"):
        deliver_run(tmp_path, state.run_id)

    after = load_run(tmp_path, state.run_id)
    assert after.status == RunStatus.BLOCKED


def test_implementer_cannot_self_certify_review(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    state = start_run("Fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT, implementer_id="agent-1")
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    with pytest.raises(PermissionError, match="cannot self-certify"):
        submit_stage(
            tmp_path,
            state.run_id,
            Stage.REVIEW,
            artifact_path=review_md,
            review_verdict="approve",
            reviewer="agent-1",
        )


def test_commit_failure_blocks_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_repo(tmp_path)
    state = start_run("Fix", repo_path=tmp_path, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    submit_stage(tmp_path, state.run_id, Stage.UNDERSTAND)
    (wt / "src" / "Main.kt").write_text("fun main() { println(2) }\n", encoding="utf-8")
    submit_stage(tmp_path, state.run_id, Stage.IMPLEMENT)
    submit_stage(tmp_path, state.run_id, Stage.VERIFY)

    review_md = run_dir_for(tmp_path, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        tmp_path,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )

    import aea.workflow as wf

    orig = wf._run_git

    def fail_commit(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args and args[0] in ("commit", "commit-tree"):
            return subprocess.CompletedProcess(args, 1, "", "hook rejected commit")
        return orig(args, cwd)

    monkeypatch.setattr(wf, "_run_git", fail_commit)
    with pytest.raises(RuntimeError, match="git commit(-tree)? failed"):
        deliver_run(tmp_path, state.run_id)
    assert load_run(tmp_path, state.run_id).status == RunStatus.BLOCKED


def _advance_to_deliver(
    repo: Path,
    edit_fn,
    task: str = "Edit Main",
) -> tuple[str, Path]:
    state = start_run(task, repo_path=repo, size=TaskSize.TRIVIAL)
    wt = Path(state.worktree_path)
    submit_stage(repo, state.run_id, Stage.UNDERSTAND)
    edit_fn(wt)
    submit_stage(repo, state.run_id, Stage.IMPLEMENT)
    submit_stage(repo, state.run_id, Stage.VERIFY)
    review_md = run_dir_for(repo, state.run_id) / "review.md"
    review_md.write_text("LGTM\n", encoding="utf-8")
    submit_stage(
        repo,
        state.run_id,
        Stage.REVIEW,
        artifact_path=review_md,
        review_verdict="approve",
    )
    return state.run_id, wt


def test_staged_secret_deleted_from_working_tree_is_not_committed(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    def edit(wt: Path) -> None:
        (wt / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
        (wt / "secret.txt").write_text("API_KEY=sk-live-secret\n", encoding="utf-8")
        subprocess.run(["git", "add", "secret.txt"], cwd=wt, check=True)
        (wt / "secret.txt").unlink()

    run_id, wt = _advance_to_deliver(tmp_path, edit)
    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED

    committed_files = (
        subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=wt,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .splitlines()
    )
    assert "secret.txt" not in committed_files
    head_tree = subprocess.run(
        ["git", "rev-parse", "HEAD^{tree}"],
        cwd=wt,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert head_tree == delivered.verified_candidate_hash
    assert head_tree == delivered.review_record["candidate_hash"]


def test_staging_different_content_after_review_cannot_alter_delivery(tmp_path: Path) -> None:
    _init_repo(tmp_path)

    def edit(wt: Path) -> None:
        (wt / "src" / "Main.kt").write_text("fun main() { println(42) }\n", encoding="utf-8")

    run_id, wt = _advance_to_deliver(tmp_path, edit)

    # Stage a different version of Main.kt in index, then restore working tree to reviewed content
    (wt / "src" / "Main.kt").write_text("fun main() { println(\"EVIL\") }\n", encoding="utf-8")
    subprocess.run(["git", "add", "src/Main.kt"], cwd=wt, check=True)
    (wt / "src" / "Main.kt").write_text("fun main() { println(42) }\n", encoding="utf-8")

    # Also stage an extra secret file and remove from working tree
    (wt / "leaked.env").write_text("TOKEN=12345\n", encoding="utf-8")
    subprocess.run(["git", "add", "leaked.env"], cwd=wt, check=True)
    (wt / "leaked.env").unlink()

    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED

    committed_main = subprocess.run(
        ["git", "show", "HEAD:src/Main.kt"],
        cwd=wt,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert committed_main == "fun main() { println(42) }\n"
    committed_files = (
        subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=wt,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .splitlines()
    )
    assert "leaked.env" not in committed_files


def test_unstaged_rename_and_assume_unchanged_are_captured_and_delivered(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    (tmp_path / "src" / "OldName.kt").write_text("fun old() = 1\n", encoding="utf-8")
    (tmp_path / "src" / "Tracked.kt").write_text("fun tracked() = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "add files"], cwd=tmp_path, check=True, capture_output=True
    )

    def edit(wt: Path) -> None:
        # Unstaged rename
        (wt / "src" / "OldName.kt").rename(wt / "src" / "NewName.kt")
        # Assume-unchanged in real index + working tree modification
        subprocess.run(
            ["git", "update-index", "--assume-unchanged", "src/Tracked.kt"],
            cwd=wt,
            check=True,
        )
        (wt / "src" / "Tracked.kt").write_text("fun tracked() = 999\n", encoding="utf-8")

    run_id, wt = _advance_to_deliver(tmp_path, edit)
    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED

    committed_files = set(
        subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=wt,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .splitlines()
    )
    assert "src/OldName.kt" not in committed_files
    assert "src/NewName.kt" in committed_files
    tracked_content = subprocess.run(
        ["git", "show", "HEAD:src/Tracked.kt"],
        cwd=wt,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert tracked_content == "fun tracked() = 999\n"


def test_mode_and_symlink_changes_participate_in_candidate_and_head_tree(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    from aea.snapshot import capture_snapshot

    base_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True, capture_output=True, text=True
    ).stdout.strip()

    # Modify file, then toggle executable bit -> candidate_hash MUST differ
    (tmp_path / "src" / "Main.kt").write_text("fun main() { println(1) }\n", encoding="utf-8")
    snap_644 = capture_snapshot(tmp_path, base_sha=base_sha)
    (tmp_path / "src" / "Main.kt").chmod(0o755)
    snap_755 = capture_snapshot(tmp_path, base_sha=base_sha)
    assert snap_644.candidate_hash != snap_755.candidate_hash

    # Symlink target change -> candidate_hash MUST differ even if target file doesn't exist
    link = tmp_path / "src" / "link.kt"
    link.symlink_to("Main.kt")
    snap_link1 = capture_snapshot(tmp_path, base_sha=base_sha)
    link.unlink()
    link.symlink_to("NonExistent.kt")
    snap_link2 = capture_snapshot(tmp_path, base_sha=base_sha)
    assert snap_link1.candidate_hash != snap_link2.candidate_hash

    # Clean up and test full delivery preserves mode + symlink
    link.unlink()
    (tmp_path / "src" / "Main.kt").write_text("fun main() {}\n", encoding="utf-8")
    (tmp_path / "src" / "Main.kt").chmod(0o644)

    def edit(wt: Path) -> None:
        (wt / "src" / "Main.kt").chmod(0o755)
        (wt / "src" / "alias.kt").symlink_to("Main.kt")

    run_id, wt = _advance_to_deliver(tmp_path, edit)
    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED

    ls_tree = subprocess.run(
        ["git", "ls-tree", "-r", "HEAD"],
        cwd=wt,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "100755 blob" in ls_tree and "src/Main.kt" in ls_tree
    assert "120000 blob" in ls_tree and "src/alias.kt" in ls_tree


def test_rewriting_commit_hook_cannot_mutate_delivered_tree(tmp_path: Path) -> None:
    _init_repo(tmp_path)
    hooks_dir = tmp_path / ".git" / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    pre_commit = hooks_dir / "pre-commit"
    pre_commit.write_text(
        "#!/bin/sh\necho 'INJECTED=1' > injected.txt\ngit add injected.txt\n",
        encoding="utf-8",
    )
    pre_commit.chmod(0o755)

    def edit(wt: Path) -> None:
        (wt / "src" / "Main.kt").write_text("fun main() { println(7) }\n", encoding="utf-8")

    run_id, wt = _advance_to_deliver(tmp_path, edit)
    delivered = deliver_run(tmp_path, run_id)
    assert delivered.status == RunStatus.COMPLETED

    committed_files = (
        subprocess.run(
            ["git", "ls-tree", "-r", "--name-only", "HEAD"],
            cwd=wt,
            check=True,
            capture_output=True,
            text=True,
        )
        .stdout.strip()
        .splitlines()
    )
    assert "injected.txt" not in committed_files


def test_head_tree_mismatch_blocks_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _init_repo(tmp_path)

    def edit(wt: Path) -> None:
        (wt / "src" / "Main.kt").write_text("fun main() { println(9) }\n", encoding="utf-8")

    run_id, wt = _advance_to_deliver(tmp_path, edit)

    import aea.workflow as wf

    orig = wf._run_git

    def corrupt_tree(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        if args[:2] == ["rev-parse", "--verify"] and args[2] == "HEAD^{tree}":
            # Simulate a mismatched HEAD tree after commit
            res = orig(args, cwd)
            if res.returncode == 0 and res.stdout.strip() != "":
                return subprocess.CompletedProcess(args, 0, "0" * 40 + "\n", "")
        return orig(args, cwd)

    monkeypatch.setattr(wf, "_run_git", corrupt_tree)
    with pytest.raises(RuntimeError, match="tree mismatch|post-check"):
        deliver_run(tmp_path, run_id)
    assert load_run(tmp_path, run_id).status == RunStatus.BLOCKED
