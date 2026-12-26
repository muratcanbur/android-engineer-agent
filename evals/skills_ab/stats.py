"""Decide whether two sets of runs differ, without assuming more than the data shows."""

from __future__ import annotations

import random
from collections.abc import Iterable, Mapping
from functools import cache
from math import comb

Counts = tuple[int, int, int, int]  # passed and total with skills, passed and total without


def p_value(cells: Iterable[Counts]) -> float:
    """Exact two-sided test. It shuffles the two arms within each task, never across tasks."""
    total: dict[int, float] = {0: 1.0}
    observed = 0
    for with_passed, with_total, without_passed, without_total in cells:
        observed += with_passed
        passed, runs = with_passed + without_passed, with_total + without_total
        cell = _hypergeometric(passed, runs, with_total)
        combined: dict[int, float] = {}
        for x, px in total.items():
            for y, py in cell:
                combined[x + y] = combined.get(x + y, 0.0) + px * py
        total = combined
    limit = total[observed] * (1 + 1e-9)
    return min(1.0, sum(p for p in total.values() if p <= limit))


@cache
def _hypergeometric(passed: int, runs: int, drawn: int) -> tuple[tuple[int, float], ...]:
    low, high = max(0, drawn - (runs - passed)), min(passed, drawn)
    ways = comb(runs, drawn)
    return tuple(
        (k, comb(passed, k) * comb(runs - passed, drawn - k) / ways) for k in range(low, high + 1)
    )


def power(
    baseline: Mapping[str, float], gain: float, repeats: int, trials: int = 1_000, seed: int = 1
) -> float:
    """How often an improvement of `gain` (0.2 = 20 points per task) would be found."""
    rng = random.Random(seed)
    found = 0
    for _ in range(trials):
        cells = []
        better = 0
        for rate in baseline.values():
            a = sum(rng.random() < min(1.0, rate + gain) for _ in range(repeats))
            b = sum(rng.random() < rate for _ in range(repeats))
            better += a - b
            cells.append((a, repeats, b, repeats))
        found += better > 0 and p_value(cells) < 0.05
    return found / trials


def verdict(p: float, difference: float) -> str:
    if p < 0.05 and difference:
        return "skills help" if difference > 0 else "skills hurt"
    return "no clear difference"
