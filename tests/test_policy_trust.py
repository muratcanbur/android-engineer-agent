"""The project policy is read from the base commit only and can only tighten the built-in one."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
import yaml

from aea.gates.authority_gate import (
    DEFAULT_POLICY,
    AuthorityPolicyError,
    classify_path,
    load_authority_policy,
    run_authority_gate,
)
from aea.models import AuthorityDecision
from aea.snapshot import resolve_git_identity

ALLOW_ALL = "forbidden: []\napproval_required: []\nallowed: ['*']\n"


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def make_repo(root: Path, files: dict[str, str]) -> str:
    root.mkdir(exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "aea@example.com")
    git(root, "config", "user.name", "AEA Test")
    for name, text in {"README.md": "# App\n", **files}.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-m", "init")
    return resolve_git_identity(root)[0]


def test_built_in_policy_matches_the_shipped_file() -> None:
    shipped = Path(__file__).resolve().parents[1] / "suite" / "rules" / "authority.yaml"
    assert yaml.safe_load(shipped.read_text(encoding="utf-8")) == DEFAULT_POLICY


@pytest.mark.parametrize("location", [".aea/authority.yaml", "suite/rules/authority.yaml"])
def test_committed_policy_cannot_loosen_the_built_in_one(tmp_path: Path, location: str) -> None:
    make_repo(tmp_path, {location: ALLOW_ALL})
    (tmp_path / "release.jks").write_text("k", encoding="utf-8")
    assert run_authority_gate(tmp_path).status == "failed"
    (tmp_path / "release.jks").unlink()
    (tmp_path / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    assert run_authority_gate(tmp_path).status == "approval_required"


def test_committed_policy_can_tighten(tmp_path: Path) -> None:
    policy = "forbidden: ['legal/**']\napproval_required: ['**/payments/**']\n"
    base = make_repo(tmp_path, {".aea/authority.yaml": policy})
    effective = load_authority_policy(tmp_path, base)
    expected = {
        "legal/terms.md": AuthorityDecision.FORBIDDEN,
        "app/src/main/payments/Pay.kt": AuthorityDecision.APPROVAL_REQUIRED,
        "app/src/main/Main.kt": AuthorityDecision.ALLOWED,
        "release.jks": AuthorityDecision.FORBIDDEN,
    }
    assert {p: classify_path(p, effective) for p in expected} == expected


def test_project_allowed_list_narrows_what_is_allowed(tmp_path: Path) -> None:
    base = make_repo(tmp_path, {".aea/authority.yaml": "allowed: ['feature/**', 'gradlew']\n"})
    effective = load_authority_policy(tmp_path, base)
    assert classify_path("feature/src/main/A.kt", effective) == AuthorityDecision.ALLOWED
    assert classify_path("app/src/main/A.kt", effective) == AuthorityDecision.APPROVAL_REQUIRED
    assert classify_path("gradlew", effective) == AuthorityDecision.APPROVAL_REQUIRED


def test_uncommitted_policy_is_not_trusted(tmp_path: Path) -> None:
    make_repo(tmp_path, {".aea/authority.yaml": "forbidden: ['src/**']\n"})
    (tmp_path / ".aea" / "authority.yaml").unlink()
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "A.kt").write_text("val a = 1\n", encoding="utf-8")
    result = run_authority_gate(tmp_path)
    assert set(result.evidence["forbidden_files"]) == {".aea/authority.yaml", "src/A.kt"}


def test_policy_of_a_project_in_a_subdirectory(tmp_path: Path) -> None:
    base = make_repo(
        tmp_path,
        {
            "android/.aea/authority.yaml": "forbidden: ['android/legal/**']\n",
            "android/legal/terms.md": "x",
        },
    )
    effective = load_authority_policy(tmp_path / "android", base)
    assert classify_path("android/legal/terms.md", effective) == AuthorityDecision.FORBIDDEN


@pytest.mark.parametrize(
    "text", ["not: [valid: yaml", "- a list\n", "allow: ['*']\n", "forbidden: 'x'\n", ""]
)
def test_malformed_committed_policy_fails_closed(tmp_path: Path, text: str) -> None:
    base = make_repo(tmp_path, {".aea/authority.yaml": text})
    with pytest.raises(AuthorityPolicyError):
        load_authority_policy(tmp_path, base)
    (tmp_path / "README.md").write_text("# Changed\n", encoding="utf-8")
    assert run_authority_gate(tmp_path).status == "failed"


def test_unreadable_base_commit_fails_closed(tmp_path: Path) -> None:
    make_repo(tmp_path, {})
    with pytest.raises(AuthorityPolicyError):
        load_authority_policy(tmp_path, "0" * 40)
