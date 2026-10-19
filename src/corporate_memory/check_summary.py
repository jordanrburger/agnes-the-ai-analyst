from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from src.corporate_memory.check_expect import ExpectError, parse_expect
from src.corporate_memory.check_grading import expected_claim
from src.corporate_memory.check_scoring import ARM_BASELINE, ARM_CANDIDATE, ROLE_PROPOSAL, ROLE_RECHECK, ROLE_REGRESSION

COUNTED = frozenset({"passed", "failed"})

PROBLEM_WORDS = {
    "timeout": "the assistant timed out",
    "turn_failed": "the chat engine failed",
    "budget_exhausted": "the daily check budget ran out",
    "concurrency_cap": "too many checks were running at once",
    "rules_not_materialised": "the memory could not be loaded",
    "overlay_not_applied": "the proposed change could not be applied",
    "rematerialised_mismatch": "the memory changed while the check ran",
    "ungradable": "the answer could not be graded",
    "lease_lost": "the check was interrupted",
}
UNKNOWN_PROBLEM = "something went wrong"


@dataclass(frozen=True)
class ArmSummary:
    arm: str
    passes: int
    attempts: int
    answer: str | None
    problems: list[str]


def expectation_text(expectations: Mapping) -> tuple[str | None, list[str]]:
    try:
        expect = parse_expect(expectations)
    except ExpectError:
        return None, []
    return expected_claim(expect), list(expect.must_not_contain)


def problem_text(reason: object) -> str:
    code = str(reason or "").split(":", 1)[0]
    return PROBLEM_WORDS.get(code, UNKNOWN_PROBLEM)


def summarise_run(run: Mapping, attempts: Sequence[Mapping]) -> ArmSummary:
    counted = sorted((a for a in attempts if a.get("status") in COUNTED), key=lambda a: a.get("ordinal") or 0)
    errors = [a for a in attempts if a.get("status") not in COUNTED and a.get("status") != "running"]
    answers = [(a.get("detail") or {}).get("answer") for a in counted]
    closed = run.get("verdict") is not None
    return ArmSummary(
        arm=str(run["arm"]),
        passes=int(run.get("passes") or 0) if closed else sum(1 for a in counted if a["status"] == "passed"),
        attempts=int(run.get("attempts") or 0) if closed else len(counted),
        answer=next((text for text in reversed(answers) if text), None),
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


def verdict_text(role: str, with_item: ArmSummary | None, without_item: ArmSummary | None) -> str:
    if with_item is None or with_item.attempts == 0:
        reasons = ", ".join(with_item.problems) if with_item and with_item.problems else "it has not run yet"
        return f"No verdict yet: {reasons}."
    if role == ROLE_RECHECK or without_item is None:
        return f"With the item in memory, {_ratio(with_item)} answers were right."
    if without_item.attempts == 0:
        reasons = ", ".join(without_item.problems) or "it has not run yet"
        return f"No verdict yet: the run without the change has no answer ({reasons})."
    counts = f"{_ratio(with_item)} answers were right with it and {_ratio(without_item)} without it"
    if _rate(with_item) > _rate(without_item):
        return f"The change helps: {counts}."
    if _rate(with_item) < _rate(without_item):
        return f"The change makes answers worse: {counts}."
    return f"The change makes no difference: {counts}."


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
