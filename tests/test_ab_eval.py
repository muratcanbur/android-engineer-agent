"""Tests for controlled baseline vs AEA A/B evaluation runner (#22)."""

from __future__ import annotations

import json
from pathlib import Path

from evals.ab_runner import ABRunConfig, PairedRunRecord, run_ab_evaluation


def test_ab_runner_blocks_without_paid_api_authorization(tmp_path: Path) -> None:
    cfg = ABRunConfig(model="gemini-2.5-pro", runtime="antigravity", base_revision="HEAD")
    tasks = [{"id": "feat-01"}, {"id": "bug-01"}]
    report = run_ab_evaluation(tasks, cfg, driver=None, output_dir=tmp_path)
    assert report.stopped_early is True
    assert len(report.records) == 4
    assert all(r.status == "blocked" for r in report.records)
    saved = json.loads((tmp_path / "ab_results.json").read_text(encoding="utf-8"))
    assert len(saved["records"]) == 4


def test_ab_runner_paired_execution_and_cost_cap(tmp_path: Path) -> None:
    cfg = ABRunConfig(
        model="claude-sonnet",
        runtime="claude",
        base_revision="abc123",
        repeats=1,
        run_order="alternating",
        max_cost_usd=1.0,
    )
    tasks = [{"id": "feat-01"}, {"id": "bug-01"}, {"id": "sec-01"}]

    def mock_driver(task: dict, arm: str, _cfg: ABRunConfig) -> PairedRunRecord:
        return PairedRunRecord(
            task_id=task["id"],
            arm=arm,
            repeat_index=0,
            order_index=0,
            status="completed" if arm == "aea" else "failed",
            task_success=(arm == "aea"),
            regressions=0 if arm == "aea" else 1,
            first_pass_acceptance=(arm == "aea"),
            token_consumption=12000 if arm == "aea" else 15000,
            execution_time_seconds=30.0,
            human_interventions=0,
            estimated_cost_usd=0.30,
        )

    report = run_ab_evaluation(tasks, cfg, driver=mock_driver, output_dir=tmp_path)
    assert report.stopped_early is True
    assert "Cost cap" in (report.stop_reason or "")
    # Stopped after 4th record (4 * 0.30 = 1.20 >= 1.0)
    assert len(report.records) == 4
    assert report.records[0].arm == "baseline"
    assert report.records[1].arm == "aea"
    assert report.records[2].arm == "aea"
    assert report.records[3].arm == "baseline"
