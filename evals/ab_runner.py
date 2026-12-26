"""Controlled baseline vs. AEA paired A/B evaluation runner."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


@dataclass
class ABRunConfig:
    """Controlled experiment configuration."""

    model: str
    runtime: str
    base_revision: str
    time_budget_seconds: int = 420
    token_budget: int = 80000
    repeats: int = 1
    run_order: str = "alternating"  # baseline_first | aea_first | alternating
    allow_paid_api: bool = False
    max_cost_usd: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PairedRunRecord:
    """Single arm (baseline or aea) execution record with raw metrics."""

    task_id: str
    arm: str  # "baseline" | "aea"
    repeat_index: int
    order_index: int
    status: str  # "completed" | "failed" | "blocked"
    task_success: bool
    regressions: int
    first_pass_acceptance: bool
    token_consumption: int
    execution_time_seconds: float
    human_interventions: int
    estimated_cost_usd: float = 0.0
    security_passed: bool = True
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ABExperimentReport:
    """Complete A/B evaluation report preserving all raw, failed, and blocked runs."""

    generated_at: str
    config: ABRunConfig
    records: list[PairedRunRecord] = field(default_factory=list)
    stopped_early: bool = False
    stop_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "generated_at": self.generated_at,
            "config": self.config.to_dict(),
            "records": [r.to_dict() for r in self.records],
            "stopped_early": self.stopped_early,
            "stop_reason": self.stop_reason,
        }


ArmDriver = Callable[[dict[str, Any], str, ABRunConfig], PairedRunRecord]


def run_ab_evaluation(
    tasks: list[dict[str, Any]],
    config: ABRunConfig,
    driver: ArmDriver | None = None,
    output_dir: Path | None = None,
) -> ABExperimentReport:
    """Run controlled baseline vs AEA evaluation without silent paid API usage."""
    now = datetime.now(UTC).isoformat()
    records: list[PairedRunRecord] = []
    total_cost = 0.0
    stopped_early = False
    stop_reason: str | None = None

    if driver is None and not config.allow_paid_api:
        for idx, t in enumerate(tasks):
            for arm in ("baseline", "aea"):
                records.append(
                    PairedRunRecord(
                        task_id=t["id"],
                        arm=arm,
                        repeat_index=0,
                        order_index=idx,
                        status="blocked",
                        task_success=False,
                        regressions=0,
                        first_pass_acceptance=False,
                        token_consumption=0,
                        execution_time_seconds=0.0,
                        human_interventions=0,
                        error="Paid API execution disabled (allow_paid_api=False).",
                    )
                )
        report = ABExperimentReport(
            generated_at=now,
            config=config,
            records=records,
            stopped_early=True,
            stop_reason="Stopped before incurring paid API usage (allow_paid_api=False).",
        )
    else:
        if driver is None:
            raise RuntimeError(
                "Live paired A/B driver is not configured; provide an explicit authorized driver."
            )
        order_idx = 0
        for rep in range(config.repeats):
            for t_idx, t in enumerate(tasks):
                aea_first = config.run_order == "aea_first" or (
                    config.run_order == "alternating" and (t_idx + rep) % 2 == 1
                )
                arms = ("aea", "baseline") if aea_first else ("baseline", "aea")
                for arm in arms:
                    rec = driver(t, arm, config)
                    rec.repeat_index = rep
                    rec.order_index = order_idx
                    order_idx += 1
                    records.append(rec)
                    total_cost += rec.estimated_cost_usd
                    if config.max_cost_usd > 0 and total_cost >= config.max_cost_usd:
                        stopped_early = True
                        stop_reason = (
                            f"Cost cap ${config.max_cost_usd:.2f} reached "
                            f"(spent ${total_cost:.2f}); stopped without hidden retries."
                        )
                        break
                if stopped_early:
                    break
            if stopped_early:
                break
        report = ABExperimentReport(
            generated_at=now,
            config=config,
            records=records,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "ab_results.json").write_text(
            json.dumps(report.to_dict(), indent=2) + "\n", encoding="utf-8"
        )
    return report
