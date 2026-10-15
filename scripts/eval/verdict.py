from __future__ import annotations

import random
from collections.abc import Iterable
from dataclasses import dataclass
from statistics import mean
from typing import Literal

from scripts.eval.grade import ScoredRow, mean_composite_by_prompt

Verdict = Literal["earns", "does_not_earn", "inconclusive", "inconclusive_judge"]


@dataclass(frozen=True)
class Comparison:
    mean_diff: float
    low: float
    high: float
    n_questions: int
    verdict: Verdict
    next_test: str | None


def paired_diffs(
    rows: list[ScoredRow], a: str, b: str, *, questions: Iterable[str] | None = None
) -> tuple[list[float], int]:
    means = mean_composite_by_prompt(rows)
    prompts = set(questions) if questions is not None else {pid for (arm, pid) in means if arm in (a, b)}
    diffs: list[float] = []
    dropped = 0
    for pid in sorted(prompts):
        left, right = means.get((a, pid)), means.get((b, pid))
        if left is None or right is None:
            dropped += 1
            continue
        diffs.append(left - right)
    return diffs, dropped


def paired_interval(diffs: list[float], *, resamples: int, seed: int) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    stats = sorted(mean(rng.choices(diffs, k=n)) for _ in range(resamples))
    return stats[int(0.025 * resamples)], stats[int(0.975 * resamples) - 1]


def decide(diffs: list[float], *, bar: float, resamples: int, seed: int, next_test: str) -> Comparison:
    if not diffs:
        return Comparison(0.0, 0.0, 0.0, 0, "inconclusive", next_test)
    low, high = paired_interval(diffs, resamples=resamples, seed=seed)
    m = mean(diffs)
    verdict: Verdict
    if m >= bar and low > 0:
        verdict = "earns"
    elif high < bar:
        verdict = "does_not_earn"
    else:
        verdict = "inconclusive"
    return Comparison(m, low, high, len(diffs), verdict, next_test if verdict == "inconclusive" else None)


def audit_pairs(judge_rows: list[ScoredRow], human_rows: list[ScoredRow]) -> list[tuple[float, float]]:
    judged = {(r.arm, r.prompt_id, r.run_index): r.composite for r in judge_rows}
    pairs: list[tuple[float, float]] = []
    for h in human_rows:
        j = judged.get((h.arm, h.prompt_id, h.run_index))
        if j is not None and h.composite is not None:
            pairs.append((j, h.composite))
    return pairs


def agreement_share(pairs: list[tuple[float, float]], *, within: float) -> float | None:
    if not pairs:
        return None
    return sum(abs(j - h) <= within for j, h in pairs) / len(pairs)


def audit_agreement(judge_rows: list[ScoredRow], human_rows: list[ScoredRow], *, within: float) -> float | None:
    return agreement_share(audit_pairs(judge_rows, human_rows), within=within)
