from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.session_analysis.topic_findings import (
    LOW_SUCCESS,
    RECURRING_MISSING_KNOWLEDGE,
    REPEATED_TEACHING,
    Baseline,
    FindingThresholds,
    NodeStats,
    evaluate,
    reconcile,
)

DEFAULTS = FindingThresholds()
INSTANCE = Baseline(conversations=1000, succeeded=800, teaching_signals=100)
NOW = datetime(2026, 10, 21, tzinfo=UTC)


def _node(**overrides) -> NodeStats:
    base = {
        "node_id": "n",
        "level": "topic",
        "conversations": 20,
        "users": 3,
        "succeeded": 13,
        "failures": 7,
        "behavioral_failures": 5,
    }
    return NodeStats(**{**base, **overrides})


def test_low_success_fires_at_exactly_the_default_thresholds():
    found = evaluate(_node(), INSTANCE, DEFAULTS)

    assert set(found) == {LOW_SUCCESS}
    assert found[LOW_SUCCESS]["gap_points"] == 15.0


@pytest.mark.parametrize(
    "overrides",
    [
        {"conversations": 19, "succeeded": 12},
        {"users": 2},
        {"succeeded": 14, "failures": 6},
        {"behavioral_failures": 4},
    ],
    ids=["too_few_conversations", "too_few_people", "gap_under_15_points", "mostly_technical_failures"],
)
def test_low_success_needs_every_part_of_its_condition(overrides):
    assert LOW_SUCCESS not in evaluate(_node(**overrides), INSTANCE, DEFAULTS)


def test_recurring_missing_knowledge_counts_signals_and_the_people_they_come_from():
    healthy = {"succeeded": 20, "failures": 0, "behavioral_failures": 0}

    assert RECURRING_MISSING_KNOWLEDGE in evaluate(
        _node(**healthy, missing_knowledge_signals=3, missing_knowledge_users=2), INSTANCE, DEFAULTS
    )
    assert not evaluate(_node(**healthy, missing_knowledge_signals=9, missing_knowledge_users=1), INSTANCE, DEFAULTS)
    assert not evaluate(_node(**healthy, missing_knowledge_signals=2, missing_knowledge_users=2), INSTANCE, DEFAULTS)


def test_repeated_teaching_compares_the_rate_per_conversation_with_the_instance():
    healthy = {"succeeded": 20, "failures": 0, "behavioral_failures": 0}

    at_twice = evaluate(_node(**healthy, teaching_signals=4, teaching_users=3), INSTANCE, DEFAULTS)
    assert at_twice[REPEATED_TEACHING]["multiple"] == 2.0
    assert not evaluate(_node(**healthy, teaching_signals=3, teaching_users=3), INSTANCE, DEFAULTS)
    assert not evaluate(_node(**healthy, teaching_signals=40, teaching_users=2), INSTANCE, DEFAULTS)
    no_teaching_anywhere = Baseline(conversations=1000, succeeded=800, teaching_signals=0)
    assert not evaluate(_node(**healthy, teaching_signals=4, teaching_users=3), no_teaching_anywhere, DEFAULTS)


def test_an_empty_window_flags_nothing():
    empty = _node(conversations=0, users=0, succeeded=0, failures=0, behavioral_failures=0)

    assert evaluate(empty, Baseline(0, 0, 0), DEFAULTS) == {}


def _finding(status: str, last_held_days_ago: float) -> dict:
    return {"id": "f", "status": status, "window_end": NOW - timedelta(days=last_held_days_ago)}


@pytest.mark.parametrize(
    ("current", "holds", "last_run_days_ago", "expected"),
    [
        (None, True, None, "open"),
        (None, False, None, "none"),
        (_finding("resolved", 1), True, 1, "open"),
        (_finding("open", 1), True, 1, "hold"),
        (_finding("acted", 40), True, 1, "hold"),
        (_finding("open", 29), False, 1, "none"),
        (_finding("open", 30), False, 1, "resolve"),
        (_finding("acted", 30), False, 1, "resolve"),
        (_finding("dismissed", 2), True, 1, "hold"),
        (_finding("dismissed", 31), False, 1, "none"),
        (_finding("dismissed", 31), True, 1, "open"),
        (_finding("dismissed", 31), True, 31, "hold"),
        (_finding("dismissed", 31), True, None, "hold"),
    ],
    ids=[
        "first_time",
        "nothing_to_do",
        "recurs_after_resolving",
        "still_holds",
        "acted_still_holds",
        "clear_for_less_than_a_window",
        "clear_for_a_full_window_resolves",
        "acted_on_resolves_too",
        "dismissed_keeps_quiet_while_it_holds",
        "dismissed_never_becomes_resolved",
        "dismissed_comes_back_after_a_clear_window",
        "dismissed_stays_quiet_when_no_run_saw_it_clear",
        "dismissed_stays_quiet_on_the_first_run",
    ],
)
def test_a_finding_resolves_only_after_its_condition_stays_clear_for_a_full_window(
    current, holds, last_run_days_ago, expected
):
    last_run = None if last_run_days_ago is None else NOW - timedelta(days=last_run_days_ago)
    assert reconcile(current, holds=holds, now=NOW, window_days=30, last_run=last_run) == expected
