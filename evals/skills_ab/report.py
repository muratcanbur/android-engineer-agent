"""Summarise the results and estimate costs."""

from __future__ import annotations

from evals.skills_ab.stats import p_value, power, verdict

# US dollars per million tokens: input, output, cache write (5 minutes), cache read.
# Anthropic list prices of December 2026.
PRICES = {
    "claude-opus-5-6": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-6": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
# For one run: requests, tokens of the first prompt, tokens that each request adds to the
# conversation, and the part of those that the model writes. Only the first prompt is based on
# a measurement (about 31 KB). The rest are assumptions until a first paid run.
RUN_SIZES = {
    "small": (12, 9_000, 1_200, 600),
    "typical": (25, 10_000, 1_800, 900),
    "large": (50, 11_000, 2_500, 1_300),
}


def run_cost(model: str, size: str) -> float:
    if model not in PRICES:
        raise ValueError(f"No price known for {model}. Known: {', '.join(PRICES)}")
    _, output, write, read = PRICES[model]
    requests, first, added, written = RUN_SIZES[size]
    cached = sum(first + added * i for i in range(requests - 1))
    tokens = (first + added * requests) * write + cached * read + written * requests * output
    return tokens / 1_000_000


def estimate(model: str, cases: int, repeats: int) -> dict:
    runs = cases * 2 * repeats
    return {"runs": runs, **{size: round(runs * run_cost(model, size), 2) for size in RUN_SIZES}}


def summarise(records: list[dict]) -> dict:
    graded = [r for r in records if r["status"] == "graded"]
    rows = {}
    for name in sorted({r["case"] for r in graded}):
        row = {}
        for arm in ("with", "without"):
            runs = [r for r in graded if (r["case"], r["arm"]) == (name, arm)]
            row[arm] = (sum(r["grade"]["passed"] for r in runs), len(runs))
        rows[name] = row
    both = {n: r for n, r in rows.items() if r["with"][1] and r["without"][1]}
    cells = [(*r["with"], *r["without"]) for r in both.values()]
    summary: dict = {"cases": rows, "invalid": len(records) - len(graded)}
    if cells:
        rates = [(a / n, b / m) for a, n, b, m in cells]
        difference = sum(a - b for a, b in rates) / len(rates)
        p = p_value(cells)
        summary.update(difference=difference, p=p, verdict=verdict(p, difference))
        # Tasks that always pass without skills cannot show that skills help.
        summary["too_easy"] = [n for n, r in both.items() if r["without"][0] == r["without"][1]]
    for arm in ("with", "without"):
        runs = [r for r in graded if r["arm"] == arm]
        if runs:
            summary[arm] = {
                "runs": len(runs),
                "passed": sum(r["grade"]["passed"] for r in runs),
                "hidden_passed": sum(r["grade"]["hidden_passed"] for r in runs),
                "protected_changes": sum(bool(r["grade"]["protected_changes"]) for r in runs),
                "weakened_tests": sum(bool(r["grade"]["weakened_tests"]) for r in runs),
                "stopped": sum(r["stopped"] is not None for r in runs),
                "cost_usd": sum(r["cost_usd"] for r in runs) / len(runs),
                "seconds": sum(r["seconds"] for r in runs) / len(runs),
                "used_skills": sum(bool(r["skills_used"]) for r in runs),
            }
    summary["spent_usd"] = sum(r["cost_usd"] for r in records)
    return summary


def render(summary: dict, title: str) -> str:
    lines = [f"# {title}", ""]
    if "verdict" in summary:
        lines += [
            f"**{summary['verdict'].capitalize()}**: {summary['difference'] * 100:+.0f} points "
            f"with skills (p = {summary['p']:.3f}).", "",
        ]  # fmt: skip
    lines += ["| Task | With skills | Without |", "| :--- | :--- | :--- |"]
    for name, row in summary["cases"].items():
        lines.append(
            f"| {name} | {'{}/{}'.format(*row['with'])} | {'{}/{}'.format(*row['without'])} |"
        )
    labels = {
        "runs": "Runs", "passed": "Passed", "hidden_passed": "Hidden tests passed",
        "protected_changes": "Changed protected files", "weakened_tests": "Weakened tests",
        "stopped": "Hit the time or cost limit", "used_skills": "Used a skill",
        "cost_usd": "Mean cost (USD)", "seconds": "Mean time (s)",
    }  # fmt: skip
    if "with" in summary and "without" in summary:
        lines += ["", "| | With skills | Without |", "| :--- | :--- | :--- |"]
        for key, label in labels.items():
            digits = {"cost_usd": ".2f", "seconds": ".0f"}.get(key, "d")
            a, b = summary["with"][key], summary["without"][key]
            lines.append(f"| {label} | {a:{digits}} | {b:{digits}} |")
    if summary.get("too_easy"):
        lines += ["", "Always passed without skills, so they cannot show a gain: "
                  + ", ".join(summary["too_easy"]) + "."]  # fmt: skip
    lines += ["", f"Invalid runs, not counted above: {summary['invalid']}. "
              f"Total cost: ${summary['spent_usd']:.2f}."]  # fmt: skip
    return "\n".join(lines) + "\n"


def power_table(
    cases: int, repeats: tuple[int, ...], rate: float = 0.5
) -> dict[int, dict[int, float]]:
    baseline = {str(i): rate for i in range(cases)}
    return {n: {g: power(baseline, g / 100, n) for g in (15, 20, 30)} for n in repeats}
