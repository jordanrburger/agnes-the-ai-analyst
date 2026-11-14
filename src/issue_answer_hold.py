from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

SWITCH = "issue_answer_first"
ROUTE_JOB_KIND = "issue-answer-route"
TIMEOUT_JOB_KIND = "issue-answer-timeout"
MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 120
SWEEP_GRACE_SECONDS = 300
SWEEP_LIMIT = 100
ACTIVE_STATES = ("answering", "solved")
HOLDING_TRIAGE_STATES = ("decided", "failed")

VERDICT_SOLVED = "solved"
VERDICT_ESCALATE = "escalate"
RESOLVE_AFTER_WORKING_DAYS = 7

OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_STAFF = "staff"
OUTCOME_ESCALATED = "escalated"
OUTCOME_REASONS = {
    OUTCOME_TIMED_OUT: "no automated answer in time",
    OUTCOME_STAFF: "a person acted on it",
    OUTCOME_ESCALATED: "the automated answer passed it on",
}


def answer_first_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH))


def holds(report: Mapping[str, Any], *, state: str, sensitive: bool) -> bool:
    from src.issue_connectors import connectors_on, withheld_from_connectors

    return (
        state in HOLDING_TRIAGE_STATES
        and not sensitive
        and not report.get("external_key")
        and report.get("status") != "resolved"
        and not withheld_from_connectors(report)
        and answer_first_on()
        and connectors_on()
    )


def resolve_after(answered_at: datetime) -> datetime:
    day, counted = answered_at.astimezone(UTC), 0
    while counted < RESOLVE_AFTER_WORKING_DAYS:
        day += timedelta(days=1)
        if day.weekday() < 5:
            counted += 1
    return day
