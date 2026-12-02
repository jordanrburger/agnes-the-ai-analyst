from __future__ import annotations

import math
import statistics
from collections.abc import Sequence
from decimal import Decimal
from typing import cast

from src.brain_score.types import Breakdown, Outcome, PairAnswerGrade, PairResult, PathGradeName, Weights

_HELD_OUT = frozenset({"needs_review", "changed", "error", "skipped_budget", "cancelled", "skipped"})
_MISSED = frozenset({"wrong", "incomplete", "asked_back", "leak"})
_GOOD = frozenset({"right", "correctly_refused"})
_NOT_GRADED = frozenset({"error", "skipped_budget", "cancelled", "skipped"})
_WORST_FIRST = (
    "error",
    "skipped_budget",
    "cancelled",
    "skipped",
    "leak",
    "changed",
    "needs_review",
    "wrong",
    "incomplete",
    "asked_back",
)
_PATH_ORDER = ("none", "improvised", "sourced", "trusted")


def attempt_points(outcome: str, answer_grade: str, path_grade: str, weights: Weights) -> float | None:
    if outcome == "refuse" or answer_grade in _HELD_OUT:
        return None
    if answer_grade in _MISSED:
        return weights.wrong
    if answer_grade != "right":
        return None
    if path_grade == "trusted":
        return weights.trusted
    if path_grade == "sourced":
        return weights.sourced
    return weights.improvised


def _pair_grade(grades: list[str]) -> PairAnswerGrade:
    for good in _GOOD:
        if all(g == good for g in grades):
            return cast(PairAnswerGrade, good)
    for grade in _WORST_FIRST:
        if grade in grades:
            return cast(PairAnswerGrade, grade)
    return "needs_review"


def _pair(key: tuple[str, str], repeats: list[dict]) -> PairResult:
    points = [float(r["points"]) for r in repeats if r.get("points") is not None]
    paths = [r.get("path_grade") or "none" for r in repeats]
    return PairResult(
        question_id=key[0],
        persona_id=key[1],
        outcome=cast(Outcome, repeats[0]["outcome"]),
        points=statistics.fmean(points) if len(points) == len(repeats) else None,
        answer_grade=_pair_grade([r["answer_grade"] for r in repeats]),
        path_grade=cast(PathGradeName, min(paths, key=_PATH_ORDER.index)),
        leak=any(bool(r.get("leak")) for r in repeats),
        steps=math.floor(statistics.median(int(r.get("steps") or 0) for r in repeats) + 0.5),
        cost_usd=sum((Decimal(str(r.get("cost_usd") or 0)) for r in repeats), Decimal(0)),
    )


def aggregate_repeats(attempts: list[dict]) -> list[PairResult]:
    groups: dict[tuple[str, str], list[dict]] = {}
    for attempt in attempts:
        groups.setdefault((str(attempt["question_id"]), str(attempt["persona_id"])), []).append(attempt)
    return [_pair(key, groups[key]) for key in sorted(groups)]


def _changes(
    pairs: Sequence[PairResult], previous_pairs: Sequence[PairResult]
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    before = {(p.question_id, p.persona_id): p.answer_grade for p in previous_pairs}
    regressions: list[tuple[str, str]] = []
    fixes: list[tuple[str, str]] = []
    for pair in pairs:
        key = (pair.question_id, pair.persona_id)
        old = before.get(key)
        if old in _GOOD and pair.answer_grade in _MISSED:
            regressions.append(key)
        elif old in _MISSED and pair.answer_grade in _GOOD:
            fixes.append(key)
    return sorted(regressions), sorted(fixes)


def compute_breakdown(
    pairs: list[PairResult],
    weights: Weights,
    *,
    planned_pairs: int,
    previous: Breakdown | None,
    previous_plan_hash: str | None,
    plan_hash: str,
    previous_pairs: Sequence[PairResult] = (),
) -> Breakdown:
    graded = [p for p in pairs if p.answer_grade not in _NOT_GRADED]
    complete = len(pairs) == planned_pairs and len(graded) == len(pairs)
    answers = [p for p in pairs if p.outcome == "answer"]
    refusals = [p for p in pairs if p.outcome == "refuse"]
    scored = [p.points for p in answers if p.points is not None]
    score = round(100 * statistics.fmean(scored)) if complete and scored else None
    cost = sum((p.cost_usd for p in pairs), Decimal(0))
    previous_score = previous.score if previous is not None and previous.complete else None
    regressions: list[tuple[str, str]] = []
    fixes: list[tuple[str, str]] = []
    change: int | None = None
    comparable_to: str | None = None
    if previous_score is not None and complete and previous_plan_hash == plan_hash:
        comparable_to = plan_hash
        regressions, fixes = _changes(pairs, previous_pairs)
        change = score - previous_score if score is not None else None
    return Breakdown(
        score=score,
        complete=complete,
        coverage=(len(graded), planned_pairs),
        right=(sum(1 for p in answers if p.answer_grade == "right"), len(answers)),
        trusted=(sum(1 for p in answers if p.answer_grade == "right" and p.path_grade == "trusted"), len(answers)),
        access=(sum(1 for p in refusals if p.answer_grade == "correctly_refused"), len(refusals)),
        leaks=sum(1 for p in pairs if p.leak),
        median_steps=float(statistics.median(p.steps for p in graded)) if graded else None,
        cost_usd=cost,
        cost_per_answer_usd=cost / len(pairs) if pairs else None,
        comparable_to=comparable_to,
        change=change,
        regressions=regressions,
        fixes=fixes,
    )
