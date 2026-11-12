from __future__ import annotations

import random
from dataclasses import dataclass
from statistics import mean
from typing import Literal

Verdict = Literal["earns", "does_not_earn", "inconclusive", "inconclusive_judge"]


@dataclass(frozen=True)
class Comparison:
    mean_diff: float
    low: float
    high: float
    n_questions: int
    verdict: Verdict
    next_test: str | None


def paired_interval(diffs: list[float], *, resamples: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    stats = sorted(mean(rng.choices(diffs, k=n)) for _ in range(resamples))
    return stats[int(0.025 * resamples)], stats[int(0.975 * resamples) - 1]


def decide(
    diffs: list[float], *, bar: float, resamples: int, seed: int, next_test: str, no_below: float | None = None
) -> Comparison:
    if not diffs:
        return Comparison(0.0, 0.0, 0.0, 0, "inconclusive", next_test)
    low, high = paired_interval(diffs, resamples=resamples, seed=seed)
    m = mean(diffs)
    verdict: Verdict
    if m >= bar and low > 0:
        verdict = "earns"
    elif high < (bar if no_below is None else no_below):
        verdict = "does_not_earn"
    else:
        verdict = "inconclusive"
    return Comparison(m, low, high, len(diffs), verdict, next_test if verdict == "inconclusive" else None)
