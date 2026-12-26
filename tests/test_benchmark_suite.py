"""Tests for the 20-task reference benchmark suite and task acceptance contract (#17)."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
BENCHMARK_DIR = REPO_ROOT / "evals" / "benchmark"
FIXTURES_DIR = REPO_ROOT / "evals" / "fixtures"


def test_benchmark_manifest_has_20_tasks_and_valid_contract() -> None:
    manifest = yaml.safe_load((BENCHMARK_DIR / "manifest.yaml").read_text(encoding="utf-8"))
    tasks = manifest["tasks"]
    assert len(tasks) == 20

    counts = Counter(t["category"] for t in tasks)
    assert counts == {
        "feature": 5,
        "bug_fix": 5,
        "architecture_refactor": 3,
        "testing": 3,
        "security": 2,
        "performance": 2,
    }

    ids = [t["id"] for t in tasks]
    assert len(set(ids)) == 20

    for t in tasks:
        fixture_dir = FIXTURES_DIR / t["fixture"]
        assert fixture_dir.is_dir(), f"Missing fixture {t['fixture']}"
        assert t["size"] in ("trivial", "standard", "complex")
        assert t["risk"] in ("low", "medium", "high")
        assert t["time_budget_seconds"] > 0
        assert t["token_budget"] > 0
        assert len(t["acceptance_checks"]) >= 1
        assert len(t["expected_evidence"]) >= 1
        # Ensure hidden regression checks are not leaked inside fixtures
        hidden = t["hidden_regression_check"]
        assert not (fixture_dir / hidden).exists()
