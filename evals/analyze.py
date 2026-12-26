"""Paired benchmark outcome analyzer with pre-defined thresholds and GO/NO-GO decision."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from evals.ab_runner import ABExperimentReport, PairedRunRecord


@dataclass(frozen=True)
class EvaluationThresholds:
    """Pre-defined success thresholds established prior to interpreting results."""

    min_aea_pass_rate: float = 0.80
    max_regression_rate: float = 0.05
    min_first_pass_rate: float = 0.70
    min_completed_pairs: int = 5


@dataclass
class CategoryStats:
    category: str
    pairs: int = 0
    baseline_success: int = 0
    aea_success: int = 0
    aea_first_pass: int = 0
    baseline_regressions: int = 0
    aea_regressions: int = 0
    blocked_runs: int = 0
    avg_baseline_tokens: float = 0.0
    avg_aea_tokens: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EvaluationAnalysis:
    decision: str  # "GO" | "NO_GO"
    thresholds: EvaluationThresholds
    completed_pairs: int
    blocked_runs: int
    aea_pass_rate: float
    baseline_pass_rate: float
    aea_first_pass_rate: float
    aea_regression_rate: float
    baseline_regression_rate: float = 0.0
    avg_aea_tokens: float = 0.0
    avg_baseline_tokens: float = 0.0
    avg_aea_cost_usd: float = 0.0
    avg_baseline_cost_usd: float = 0.0
    avg_aea_time_seconds: float = 0.0
    avg_baseline_time_seconds: float = 0.0
    aea_security_pass_rate: float = 0.0
    baseline_security_pass_rate: float = 0.0
    by_category: list[CategoryStats] = field(default_factory=list)
    verified_claims: list[str] = field(default_factory=list)
    unresolved_claims: list[str] = field(default_factory=list)
    sample_limitations: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision": self.decision,
            "thresholds": asdict(self.thresholds),
            "completed_pairs": self.completed_pairs,
            "blocked_runs": self.blocked_runs,
            "aea_pass_rate": self.aea_pass_rate,
            "baseline_pass_rate": self.baseline_pass_rate,
            "aea_first_pass_rate": self.aea_first_pass_rate,
            "aea_regression_rate": self.aea_regression_rate,
            "baseline_regression_rate": self.baseline_regression_rate,
            "avg_aea_tokens": self.avg_aea_tokens,
            "avg_baseline_tokens": self.avg_baseline_tokens,
            "avg_aea_cost_usd": self.avg_aea_cost_usd,
            "avg_baseline_cost_usd": self.avg_baseline_cost_usd,
            "avg_aea_time_seconds": self.avg_aea_time_seconds,
            "avg_baseline_time_seconds": self.avg_baseline_time_seconds,
            "aea_security_pass_rate": self.aea_security_pass_rate,
            "baseline_security_pass_rate": self.baseline_security_pass_rate,
            "by_category": [c.to_dict() for c in self.by_category],
            "verified_claims": self.verified_claims,
            "unresolved_claims": self.unresolved_claims,
            "sample_limitations": self.sample_limitations,
        }


def analyze_ab_report(
    report: ABExperimentReport,
    task_categories: dict[str, str],
    thresholds: EvaluationThresholds | None = None,
) -> EvaluationAnalysis:
    """Analyze paired A/B evaluation outcomes against pre-defined thresholds."""
    th = thresholds or EvaluationThresholds()
    by_pair: dict[tuple[str, int], dict[str, PairedRunRecord]] = {}
    blocked = 0

    for rec in report.records:
        if rec.status == "blocked":
            blocked += 1
        by_pair.setdefault((rec.task_id, rec.repeat_index), {})[rec.arm] = rec

    cat_map: dict[str, CategoryStats] = {}
    cat_tokens: dict[str, dict[str, list[int]]] = {}
    completed_pairs = 0
    total_aea_pass = 0
    total_base_pass = 0
    total_aea_first = 0
    total_aea_reg = 0
    total_base_reg = 0
    total_aea_sec = 0
    total_base_sec = 0
    all_base_toks: list[int] = []
    all_aea_toks: list[int] = []
    all_base_cost: list[float] = []
    all_aea_cost: list[float] = []
    all_base_time: list[float] = []
    all_aea_time: list[float] = []

    for (task_id, _rep), arms in sorted(by_pair.items()):
        cat = task_categories.get(task_id, "uncategorized")
        stats = cat_map.setdefault(cat, CategoryStats(category=cat))
        toks = cat_tokens.setdefault(cat, {"baseline": [], "aea": []})
        b = arms.get("baseline")
        a = arms.get("aea")
        if not b or not a or b.status == "blocked" or a.status == "blocked":
            stats.blocked_runs += sum(1 for r in (b, a) if r and r.status == "blocked")
            continue

        completed_pairs += 1
        stats.pairs += 1
        if b.task_success:
            stats.baseline_success += 1
            total_base_pass += 1
        if a.task_success:
            stats.aea_success += 1
            total_aea_pass += 1
        if a.first_pass_acceptance:
            stats.aea_first_pass += 1
            total_aea_first += 1
        stats.baseline_regressions += b.regressions
        stats.aea_regressions += a.regressions
        if a.regressions > 0:
            total_aea_reg += 1
        if b.regressions > 0:
            total_base_reg += 1
        if a.security_passed:
            total_aea_sec += 1
        if b.security_passed:
            total_base_sec += 1
        toks["baseline"].append(b.token_consumption)
        toks["aea"].append(a.token_consumption)
        all_base_toks.append(b.token_consumption)
        all_aea_toks.append(a.token_consumption)
        all_base_cost.append(b.estimated_cost_usd)
        all_aea_cost.append(a.estimated_cost_usd)
        all_base_time.append(b.execution_time_seconds)
        all_aea_time.append(a.execution_time_seconds)

    for cat, stats in cat_map.items():
        b_toks = cat_tokens[cat]["baseline"]
        a_toks = cat_tokens[cat]["aea"]
        stats.avg_baseline_tokens = round(sum(b_toks) / len(b_toks), 1) if b_toks else 0.0
        stats.avg_aea_tokens = round(sum(a_toks) / len(a_toks), 1) if a_toks else 0.0

    aea_pass_rate = round(total_aea_pass / completed_pairs, 3) if completed_pairs else 0.0
    base_pass_rate = round(total_base_pass / completed_pairs, 3) if completed_pairs else 0.0
    first_pass_rate = round(total_aea_first / completed_pairs, 3) if completed_pairs else 0.0
    reg_rate = round(total_aea_reg / completed_pairs, 3) if completed_pairs else 0.0
    base_reg_rate = round(total_base_reg / completed_pairs, 3) if completed_pairs else 0.0
    aea_sec_rate = round(total_aea_sec / completed_pairs, 3) if completed_pairs else 0.0
    base_sec_rate = round(total_base_sec / completed_pairs, 3) if completed_pairs else 0.0
    avg_base_toks = round(sum(all_base_toks) / len(all_base_toks), 1) if all_base_toks else 0.0
    avg_aea_toks = round(sum(all_aea_toks) / len(all_aea_toks), 1) if all_aea_toks else 0.0
    avg_base_cost = round(sum(all_base_cost) / len(all_base_cost), 4) if all_base_cost else 0.0
    avg_aea_cost = round(sum(all_aea_cost) / len(all_aea_cost), 4) if all_aea_cost else 0.0
    avg_base_time = round(sum(all_base_time) / len(all_base_time), 2) if all_base_time else 0.0
    avg_aea_time = round(sum(all_aea_time) / len(all_aea_time), 2) if all_aea_time else 0.0

    verified: list[str] = []
    unresolved: list[str] = []
    limitations: list[str] = []

    if completed_pairs < th.min_completed_pairs:
        limitations.append(
            f"Completed pairs ({completed_pairs}) below minimum sample threshold "
            f"({th.min_completed_pairs})."
        )
        unresolved.append("Live paired model performance remains unverified below sample minimum.")
    else:
        verified.append(
            f"Paired evaluation over {completed_pairs} pairs: AEA pass={aea_pass_rate:.1%} "
            f"vs baseline={base_pass_rate:.1%}, first-pass={first_pass_rate:.1%}."
        )

    if blocked > 0:
        limitations.append(f"{blocked} run(s) were blocked (e.g. paid API disabled or cost cap).")
        unresolved.append("Blocked runs prevent full benchmark completion claim.")

    if completed_pairs > 0 and aea_pass_rate < base_pass_rate:
        unresolved.append(
            f"AEA pass rate ({aea_pass_rate:.1%}) is worse than baseline ({base_pass_rate:.1%})."
        )
    if completed_pairs > 0 and reg_rate > base_reg_rate:
        unresolved.append(
            f"AEA regression rate ({reg_rate:.1%}) exceeds baseline ({base_reg_rate:.1%})."
        )
    if completed_pairs > 0 and aea_sec_rate < base_sec_rate:
        unresolved.append(
            f"AEA security pass rate ({aea_sec_rate:.1%}) is worse than "
            f"baseline ({base_sec_rate:.1%})."
        )

    meets_thresholds = (
        completed_pairs >= th.min_completed_pairs
        and blocked == 0
        and aea_pass_rate >= th.min_aea_pass_rate
        and aea_pass_rate >= base_pass_rate
        and reg_rate <= th.max_regression_rate
        and reg_rate <= base_reg_rate
        and aea_sec_rate >= base_sec_rate
        and first_pass_rate >= th.min_first_pass_rate
    )
    decision = "GO" if meets_thresholds else "NO_GO"

    return EvaluationAnalysis(
        decision=decision,
        thresholds=th,
        completed_pairs=completed_pairs,
        blocked_runs=blocked,
        aea_pass_rate=aea_pass_rate,
        baseline_pass_rate=base_pass_rate,
        aea_first_pass_rate=first_pass_rate,
        aea_regression_rate=reg_rate,
        baseline_regression_rate=base_reg_rate,
        avg_aea_tokens=avg_aea_toks,
        avg_baseline_tokens=avg_base_toks,
        avg_aea_cost_usd=avg_aea_cost,
        avg_baseline_cost_usd=avg_base_cost,
        avg_aea_time_seconds=avg_aea_time,
        avg_baseline_time_seconds=avg_base_time,
        aea_security_pass_rate=aea_sec_rate,
        baseline_security_pass_rate=base_sec_rate,
        by_category=[cat_map[k] for k in sorted(cat_map)],
        verified_claims=verified,
        unresolved_claims=unresolved,
        sample_limitations=limitations,
    )
