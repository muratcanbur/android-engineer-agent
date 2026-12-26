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
        toks["baseline"].append(b.token_consumption)
        toks["aea"].append(a.token_consumption)

    for cat, stats in cat_map.items():
        b_toks = cat_tokens[cat]["baseline"]
        a_toks = cat_tokens[cat]["aea"]
        stats.avg_baseline_tokens = round(sum(b_toks) / len(b_toks), 1) if b_toks else 0.0
        stats.avg_aea_tokens = round(sum(a_toks) / len(a_toks), 1) if a_toks else 0.0

    aea_pass_rate = round(total_aea_pass / completed_pairs, 3) if completed_pairs else 0.0
    base_pass_rate = round(total_base_pass / completed_pairs, 3) if completed_pairs else 0.0
    first_pass_rate = round(total_aea_first / completed_pairs, 3) if completed_pairs else 0.0
    reg_rate = round(total_aea_reg / completed_pairs, 3) if completed_pairs else 0.0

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

    meets_thresholds = (
        completed_pairs >= th.min_completed_pairs
        and blocked == 0
        and aea_pass_rate >= th.min_aea_pass_rate
        and reg_rate <= th.max_regression_rate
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
        by_category=[cat_map[k] for k in sorted(cat_map)],
        verified_claims=verified,
        unresolved_claims=unresolved,
        sample_limitations=limitations,
    )
