"""Tests for Codex runtime adapter, AGENTS.md roles, and isolated workflow smoke (#23, #50)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from aea.adapters.codex import export_codex
from aea.runtime_validation import run_runtime_smoke_suite


def _suite_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "suite"


def test_codex_runtime_smoke_on_isolated_fixture(tmp_path: Path) -> None:
    res = run_runtime_smoke_suite("codex", tmp_path)
    assert res.passed is True
    assert res.layout_valid is True
    assert res.config_preserved is True
    assert res.workflow_exercised is True
    assert res.distinct_review_verified is True
    assert res.gate_failure_verified is True
    assert res.approval_boundary_verified is True
    assert res.mcp_verified is True

    agents_md = (tmp_path / "fixture-codex" / "AGENTS.md").read_text(encoding="utf-8")
    assert "aea-reviewer" in agents_md
    assert "aea-implementer" in agents_md


def test_codex_export_omits_broken_model_instructions_file_and_preserves_config(
    tmp_path: Path,
) -> None:
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir(parents=True)
    existing_cfg = codex_dir / "config.toml"
    existing_cfg.write_text('model = "o3"\n', encoding="utf-8")

    export_codex(_suite_dir(), tmp_path)

    cfg = tomllib.loads(existing_cfg.read_text(encoding="utf-8"))
    assert cfg.get("model") == "o3"
    assert cfg.get("approval_policy") == "on-request"
    assert "model_instructions_file" not in cfg
    assert (tmp_path / "AGENTS.md").is_file()


def test_real_codex_cli_starts_without_model_instructions_error(tmp_path: Path) -> None:
    codex_bin = shutil.which("codex")
    if not codex_bin:
        pytest.skip("codex CLI not installed in environment")

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    export_codex(_suite_dir(), tmp_path)

    env = {
        **os.environ,
        "CODEX_HOME": str(tmp_path / ".codex"),
        "CODEX_API_KEY": "sk-test-invalid",
        "OPENAI_BASE_URL": "http://127.0.0.1:9",
    }
    proc = subprocess.run(
        [codex_bin, "exec", "--skip-git-repo-check", "--cd", str(tmp_path), "ping"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    combined = proc.stdout + proc.stderr
    assert "failed to read model instructions file" not in combined
    assert "OpenAI Codex" in combined

