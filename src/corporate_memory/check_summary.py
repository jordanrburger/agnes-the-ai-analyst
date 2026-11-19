from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from src.corporate_memory.check_expect import ExpectError, parse_expect
from src.corporate_memory.check_grading import expected_claim
from src.corporate_memory.check_scoring import (
    ARM_BASELINE,
    ARM_CANDIDATE,
    ROLE_PROPOSAL,
    ROLE_RECHECK,
    ROLE_REGRESSION,
    ArmResult,
    clears_margin,
    got_worse,
    neighbour_worse,
)
from src.repositories.memory_checks_pg import SANDBOX_FULL, STOPPED_EARLY

COUNTED = frozenset({"passed", "failed"})

PROBLEM_WORDS = {
    "timeout": "the assistant timed out",
    "turn_failed": "the chat engine failed",
    "budget_exhausted": "the daily check budget ran out",
    "chat_limit": "a sending limit refused the turn",
    "concurrency_cap": "too many checks were running at once",
    "rules_not_materialised": "the memory could not be loaded",
    "overlay_not_applied": "the proposed change could not be applied",
    "rematerialised_mismatch": "the memory changed while the check ran",
    "ungradable": "the answer could not be graded",
    "lease_lost": "the check was interrupted",
}
UNKNOWN_PROBLEM = "something went wrong"
SCORED_REASONS = frozenset(
    {"no_lift", "checks_redrafted", "unproven", "regression", "recheck_passed", "recheck_failed", "recheck_flaky"}
)
UNFINISHED_WORDS = {
    "no_checks": "no checks could be drafted",
    "error": "a run errored",
    "budget_exhausted": "the daily check budget was spent",
    "incomplete": "the run never finished",
    "stale": "the run never finished",
    "audience_not_checkable": "it is shared with a group, and checks run only as everyone",
    "audience_group_unavailable": "the group it is shared with was deleted or has no members",
    "domains_deleted": "every memory domain it names was deleted",
    "no_domain": "it is in no memory domain",
    "directive_flagged": "it reads as an instruction",
}
UNKNOWN_UNFINISHED = "it did not finish"


@dataclass(frozen=True)
class ArmSummary:
    arm: str
    passes: int
    attempts: int
    answer: str | None
    answer_right: bool | None
    problems: list[str]


def expectation_text(expectations: Mapping) -> tuple[str | None, list[str]]:
    try:
        expect = parse_expect(expectations)
    except ExpectError:
        return None, []
    return expected_claim(expect) or ("; ".join(expect.rubric) or None), list(expect.must_not_contain)


def problem_text(reason: object) -> str:
    code = str(reason or "").split(":", 1)[0]
    return PROBLEM_WORDS.get(code, UNKNOWN_PROBLEM)


def _example(counted: Sequence[Mapping], passes: int) -> tuple[str | None, bool | None]:
    right = passes * 2 >= len(counted)
    wanted = "passed" if right else "failed"
    for attempt in reversed(counted):
        text = (attempt.get("detail") or {}).get("answer")
        if text and attempt["status"] == wanted:
            return text, right
    return None, None


def summarise_run(run: Mapping, attempts: Sequence[Mapping]) -> ArmSummary:
    counted = sorted((a for a in attempts if a.get("status") in COUNTED), key=lambda a: a.get("ordinal") or 0)
    errors = [
        a
        for a in attempts
        if a.get("status") not in COUNTED
        and a.get("status") != "running"
        and (a.get("detail") or {}).get("reason") != SANDBOX_FULL
    ]
    closed = run.get("verdict") is not None
    graded_passes = sum(1 for a in counted if a["status"] == "passed")
    answer, answer_right = _example(counted, graded_passes)
    return ArmSummary(
        arm=str(run["arm"]),
        passes=int(run.get("passes") or 0) if closed else graded_passes,
        attempts=int(run.get("attempts") or 0) if closed else len(counted),
        answer=answer,
        answer_right=answer_right,
        problems=sorted({problem_text((a.get("detail") or {}).get("reason") or a.get("status")) for a in errors}),
    )


def outcome_text(summary: ArmSummary) -> str:
    if summary.attempts == 0:
        if summary.problems:
            return f"No answer: {', '.join(summary.problems)}."
        return "Not run yet."
    text = f"{summary.passes} of {summary.attempts} answers were right."
    if summary.problems:
        text += f" Other attempts failed: {', '.join(summary.problems)}."
    return text


def _ratio(summary: ArmSummary) -> str:
    return f"{summary.passes} of {summary.attempts}"


def _rate(summary: ArmSummary) -> float:
    return summary.passes / summary.attempts


def verdict_text(role: str, with_item: ArmSummary | None, without_item: ArmSummary | None, *, margin: float) -> str:
    if with_item is None or with_item.attempts == 0:
        reasons = ", ".join(with_item.problems) if with_item and with_item.problems else "it has not run yet"
        return f"No verdict yet: {reasons}."
    if role == ROLE_RECHECK or without_item is None:
        return f"With the item in memory, {_ratio(with_item)} answers were right."
    if without_item.attempts == 0:
        reasons = ", ".join(without_item.problems) or "it has not run yet"
        return f"No verdict yet: the run without the change has no answer ({reasons})."
    counts = f"{_ratio(with_item)} right with it vs {_ratio(without_item)} without"
    if got_worse(_rate(with_item), _rate(without_item)):
        return f"Worse: {counts} (any drop fails)."
    if not got_worse(_rate(without_item), _rate(with_item)):
        return f"No change: {counts}."
    if clears_margin(_rate(with_item) - _rate(without_item), margin):
        return f"Better: {counts}."
    return f"Slightly better: {counts}."


ANSWERS_PARTIAL = "partial"
ANSWERS_EARLIER = "earlier"
ANSWERS_NONE = "none"
ANSWERS_NOTE = {
    ANSWERS_PARTIAL: " The answers below are partial.",
    ANSWERS_EARLIER: " The answers below are from an earlier check.",
    ANSWERS_NONE: "",
}


def unfinished_verdict(evaluation: Mapping, *, answers: str) -> str | None:
    status = evaluation.get("status")
    shown = ANSWERS_NOTE[answers]
    if status == "running":
        return f"Still checking.{shown}"
    if status == "abandoned":
        return f"The check stopped: the proposal was decided while it ran.{shown}"
    if status == "unverified" and evaluation.get("reason") not in SCORED_REASONS:
        why = UNFINISHED_WORDS.get(str(evaluation.get("reason") or ""), UNKNOWN_UNFINISHED)
        return f"The check didn't finish: {why}.{shown}"
    return None


def partial_outcome_text(summary: ArmSummary) -> str:
    return f"Partial: {outcome_text(summary)}"


def arm_label(role: str, arm: str) -> str:
    if role == ROLE_REGRESSION:
        return "With another change" if arm == ARM_CANDIDATE else "Without another change"
    if role == ROLE_RECHECK or arm == ARM_CANDIDATE:
        return "With it"
    return "Without it"


def latest_arms(runs: Sequence[Mapping]) -> tuple[str, str, ArmSummary | None, ArmSummary | None] | None:
    shown = [r for r in runs if r.get("role") in (ROLE_PROPOSAL, ROLE_RECHECK)]
    if not shown:
        return None
    evaluation_id, role = shown[0]["evaluation_id"], shown[0]["role"]
    arms = {r["arm"]: r["summary"] for r in shown if r["evaluation_id"] == evaluation_id}
    if role == ROLE_RECHECK:
        return evaluation_id, role, arms.get(ARM_BASELINE), None
    return evaluation_id, role, arms.get(ARM_CANDIDATE), arms.get(ARM_BASELINE)


@dataclass(frozen=True)
class ArmTotal:
    passes: int
    attempts: int


@dataclass(frozen=True)
class CheckComparison:
    check_id: str
    role: str
    with_item: ArmTotal
    without_item: ArmTotal


@dataclass(frozen=True)
class EvaluationTally:
    with_item: ArmTotal | None
    without_item: ArmTotal | None
    worse: tuple[CheckComparison, ...]
    stopped_early: bool
    skipped: tuple[CheckComparison, ...] = ()


def _total(runs: Sequence[Mapping]) -> ArmTotal:
    return ArmTotal(
        passes=sum(int(r.get("passes") or 0) for r in runs),
        attempts=sum(int(r.get("attempts") or 0) for r in runs),
    )


def _compared(check_id: str, runs: Sequence[Mapping]) -> CheckComparison | None:
    with_item = [r for r in runs if r["arm"] == ARM_CANDIDATE]
    without_item = [r for r in runs if r["arm"] == ARM_BASELINE]
    if not with_item or not without_item:
        return None
    return CheckComparison(check_id, str(runs[0]["role"]), _total(with_item), _total(without_item))


@dataclass(frozen=True)
class FairBar:
    margin: float
    expected: int


def _arm(comparison: CheckComparison, arm: str, total: ArmTotal, expected: int) -> ArmResult:
    return ArmResult(comparison.check_id, comparison.role, arm, total.passes, total.attempts, 0, expected)


def _worse(comparison: CheckComparison, fair: FairBar | None) -> bool:
    with_item, without_item = comparison.with_item, comparison.without_item
    if not with_item.attempts or not without_item.attempts:
        return False
    if fair is not None and comparison.role == ROLE_REGRESSION:
        return neighbour_worse(
            _arm(comparison, ARM_BASELINE, without_item, fair.expected),
            _arm(comparison, ARM_CANDIDATE, with_item, fair.expected),
            margin=fair.margin,
            fair=True,
        )
    return got_worse(with_item.passes / with_item.attempts, without_item.passes / without_item.attempts)


def tally_evaluation(
    runs: Sequence[Mapping], *, fair: FairBar | None = None, skip: Collection[str] = ()
) -> EvaluationTally:
    closed = [r for r in runs if r.get("verdict") is not None and r.get("role") in (ROLE_PROPOSAL, ROLE_REGRESSION)]
    by_check: dict[str, list[Mapping]] = {}
    for run in closed:
        by_check.setdefault(str(run["check_id"]), []).append(run)
    comparisons = [c for c in (_compared(check_id, rs) for check_id, rs in by_check.items()) if c is not None]
    own = [r for r in closed if r["role"] == ROLE_PROPOSAL]
    countable = len({int(r.get("attempts") or 0) for r in own}) <= 1
    return EvaluationTally(
        with_item=_total([r for r in own if r["arm"] == ARM_CANDIDATE]) if countable else None,
        without_item=_total([r for r in own if r["arm"] == ARM_BASELINE]) if countable else None,
        worse=tuple(c for c in comparisons if c.check_id not in skip and _worse(c, fair)),
        skipped=tuple(c for c in comparisons if c.check_id in skip),
        stopped_early=stopped_early(runs),
    )


def stopped_early(runs: Sequence[Mapping]) -> bool:
    return any((r.get("detail") or {}).get(STOPPED_EARLY) for r in runs)
