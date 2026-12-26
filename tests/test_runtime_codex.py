"""Tests for Codex runtime adapter, AGENTS.md roles, and isolated workflow smoke (#23)."""

from __future__ import annotations

from pathlib import Path

from aea.runtime_validation import run_runtime_smoke_suite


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
