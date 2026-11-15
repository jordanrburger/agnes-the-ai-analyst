from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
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
VERDICT_RESOLVED = "resolved"
VERDICT_NONE = "none"
RESOLVE_AFTER_WORKING_DAYS = 7
RESOLVE_SWEEP_LIMIT = 100

OUTCOME_TIMED_OUT = "timed_out"
OUTCOME_STAFF = "staff"
OUTCOME_ESCALATED = "escalated"
OUTCOME_REPORTER_ASKED = "reporter_asked"
OUTCOME_REPORTER_REPLIED = "reporter_replied"
OUTCOME_REOPENED = "reopened"
OUTCOME_NO_REPLY = "no_reply"
OUTCOME_REPORTER_RESOLVED = "reporter_resolved"
OUTCOME_REASONS = {
    OUTCOME_TIMED_OUT: "no automated answer in time",
    OUTCOME_STAFF: "a person acted on it",
    OUTCOME_ESCALATED: "the automated answer passed it on",
    OUTCOME_REPORTER_ASKED: "the reporter asked for a person",
    OUTCOME_REPORTER_REPLIED: "the reporter replied to the automated answer",
    OUTCOME_REOPENED: "the reporter replied after it was resolved",
    OUTCOME_NO_REPLY: "no reply after the automated answer",
    OUTCOME_REPORTER_RESOLVED: "the reporter's reply resolved it",
}

EFFECT_RESOLVED = "resolved"
EFFECT_ROUTED = "routed"
EFFECT_REOPENED = "reopened"
EFFECT_NONE = "none"

REPLY_NOTE = "Resolved after your reply to the automated answer. Reply here to reopen it."
SILENCE_NOTE = "Resolved automatically: no reply in 7 working days after the automated answer. Reply here to reopen it."
REOPENS_AFTER = (OUTCOME_NO_REPLY, OUTCOME_REPORTER_RESOLVED)

THANKS_SECTION = "issue_answer_first"
THANKS_KEY = "thanks_phrases"
DEFAULT_THANKS_PHRASES = (
    "thanks",
    "thank you",
    "thx",
    "ty",
    "thanks that worked",
    "that worked",
    "solved",
    "ok thanks",
    "great thanks",
    "\U0001f44d",
    "\U0001f64f",
)
_EDGE_PUNCTUATION = ".,!"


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


def thanks_phrases() -> tuple[str, ...]:
    from app.instance_config import get_value

    raw = get_value(THANKS_SECTION, THANKS_KEY, default=None)
    phrases = tuple(phrase for phrase in raw if isinstance(phrase, str)) if isinstance(raw, list) else ()
    return phrases or DEFAULT_THANKS_PHRASES


def _is_emoji(char: str) -> bool:
    return unicodedata.category(char) in ("So", "Sk", "Cf", "Mn") or char == "\ufe0f"


def _flat(text: str) -> str:
    return " ".join(text.lower().split())


def _edges_stripped(text: str) -> str:
    start, end = 0, len(text)
    while start < end and (text[start] in _EDGE_PUNCTUATION or text[start].isspace() or _is_emoji(text[start])):
        start += 1
    while end > start and (text[end - 1] in _EDGE_PUNCTUATION or text[end - 1].isspace() or _is_emoji(text[end - 1])):
        end -= 1
    return text[start:end]


def is_thanks(text: str, phrases: Iterable[str]) -> bool:
    flat = _flat(text)
    bare = flat.strip(" " + _EDGE_PUNCTUATION)
    core = _edges_stripped(flat)
    for phrase in phrases:
        wanted = _flat(phrase).strip(" " + _EDGE_PUNCTUATION)
        if not wanted:
            continue
        if bare == wanted:
            return True
        stripped = _edges_stripped(wanted)
        if stripped and core == stripped:
            return True
    return False
