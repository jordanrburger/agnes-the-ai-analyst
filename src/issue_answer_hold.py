from __future__ import annotations

from collections.abc import Mapping
from typing import Any

SWITCH = "issue_answer_first"
ROUTE_JOB_KIND = "issue-answer-route"
TIMEOUT_JOB_KIND = "issue-answer-timeout"
DEFAULT_TIMEOUT_MINUTES = 15
MIN_TIMEOUT_MINUTES = 1
MAX_TIMEOUT_MINUTES = 120
SWEEP_GRACE_SECONDS = 300
SWEEP_LIMIT = 100
ACTIVE_STATES = ("answering", "solved")
HOLDING_TRIAGE_STATES = ("decided", "failed")

OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_STAFF = "staff"
OUTCOME_REASONS = {
    OUTCOME_TIMED_OUT: "no automated answer in time",
    OUTCOME_STAFF: "a person acted on it",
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
