"""Tests for Claude Code runtime adapter and isolated workflow smoke (#20)."""

from __future__ import annotations

from pathlib import Path

from aea.runtime_validation import run_runtime_smoke_suite


def test_claude_code_runtime_smoke_on_isolated_fixture(tmp_path: Path) -> None:
    res = run_runtime_smoke_suite("claude", tmp_path)
    assert res.passed is True
    assert res.layout_valid is True
    assert res.config_preserved is True
    assert res.workflow_exercised is True
    assert res.distinct_review_verified is True
    assert res.gate_failure_verified is True
    assert res.approval_boundary_verified is True
    assert res.mcp_verified is True
