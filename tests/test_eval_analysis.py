"""Tests for benchmark outcome analyzer and GO/NO-GO threshold logic (#28)."""

from __future__ import annotations

from evals.ab_runner import ABExperimentReport, ABRunConfig, PairedRunRecord
from evals.analyze import EvaluationThresholds, analyze_ab_report


def test_analyze_ab_report_go_and_nogo() -> None:
    cfg = ABRunConfig(model="m", runtime="claude", base_revision="HEAD")
    cats = {f"t{i}": "feature" if i < 3 else "bug_fix" for i in range(5)}

    passing_records: list[PairedRunRecord] = []
    for i in range(5):
        passing_records.append(
            PairedRunRecord(
                task_id=f"t{i}",
                arm="baseline",
                repeat_index=0,
                order_index=i * 2,
                status="completed",
                task_success=(i < 3),
                regressions=1 if i >= 3 else 0,
                first_pass_acceptance=(i < 2),
                token_consumption=10000,
                execution_time_seconds=20.0,
                human_interventions=0,
            )
        )
        passing_records.append(
            PairedRunRecord(
                task_id=f"t{i}",
                arm="aea",
                repeat_index=0,
                order_index=i * 2 + 1,
                status="completed",
                task_success=True,
                regressions=0,
                first_pass_acceptance=True,
                token_consumption=12000,
                execution_time_seconds=25.0,
                human_interventions=0,
            )
        )

    rep_ok = ABExperimentReport(generated_at="now", config=cfg, records=passing_records)
    analysis_ok = analyze_ab_report(rep_ok, cats, EvaluationThresholds(min_completed_pairs=5))
    assert analysis_ok.decision == "GO"
    assert analysis_ok.aea_pass_rate == 1.0
    assert analysis_ok.baseline_pass_rate == 0.6
    assert analysis_ok.unresolved_claims == []

    # Blocked run forces NO_GO and records unresolved claims
    blocked_rec = PairedRunRecord(
        task_id="t5",
        arm="aea",
        repeat_index=0,
        order_index=10,
        status="blocked",
        task_success=False,
        regressions=0,
        first_pass_acceptance=False,
        token_consumption=0,
        execution_time_seconds=0.0,
        human_interventions=0,
    )
    rep_blocked = ABExperimentReport(
        generated_at="now", config=cfg, records=passing_records + [blocked_rec]
    )
    analysis_bad = analyze_ab_report(rep_blocked, cats)
    assert analysis_bad.decision == "NO_GO"
    assert analysis_bad.blocked_runs == 1
    assert len(analysis_bad.unresolved_claims) >= 1
