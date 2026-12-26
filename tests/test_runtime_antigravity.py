"""Tests for Antigravity runtime adapter, plugin.json, and isolated workflow smoke (#27)."""

from __future__ import annotations

import json
from pathlib import Path

from aea.runtime_validation import run_runtime_smoke_suite


def test_antigravity_runtime_smoke_on_isolated_fixture(tmp_path: Path) -> None:
    res = run_runtime_smoke_suite("antigravity", tmp_path)
    assert res.passed is True
    assert res.layout_valid is True
    assert res.config_preserved is True
    assert res.workflow_exercised is True
    assert res.distinct_review_verified is True
    assert res.gate_failure_verified is True
    assert res.approval_boundary_verified is True
    assert res.mcp_verified is True

    manifest = json.loads((tmp_path / "fixture-antigravity" / "plugin.json").read_text("utf-8"))
    assert manifest["name"] == "android-engineer-agent"
    assert "version" in manifest
