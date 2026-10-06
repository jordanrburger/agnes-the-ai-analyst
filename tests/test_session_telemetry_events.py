from datetime import UTC, datetime

import pytest

from src.session_telemetry.events import RANK, make_event, parse_time, usage_key

T0 = datetime(2026, 10, 3, 8, 0, tzinfo=UTC)


def test_rank_orders_a_turn():
    assert RANK["prompt"] < RANK["usage"] < RANK["response"] < RANK["tool_call"] < RANK["tool_result"]


def test_make_event_fills_rank_and_rejects_unknown_kind():
    event = make_event("claude_code", "s1", "p:1", "prompt", T0, content="hi")
    assert event.rank == RANK["prompt"]
    with pytest.raises(ValueError):
        make_event("claude_code", "s1", "x:1", "bogus", T0)


def test_usage_key_prefers_request_id():
    assert usage_key("req_1", "m", (1, 2, 3, 4), T0) == "u:req_1"


def test_usage_key_without_request_id_separates_two_calls_with_equal_counts():
    first = usage_key(None, "m", (1, 2, 3, 4), T0)
    second = usage_key(None, "m", (1, 2, 3, 4), datetime(2026, 10, 3, 8, 0, 5, tzinfo=UTC))
    assert first.startswith("u:h:") and second.startswith("u:h:")
    assert first != second
    assert usage_key(None, "m", (1, 2, 3, 4), T0) == first


def test_parse_time_accepts_iso_and_nanoseconds():
    assert parse_time("2026-10-03T08:00:00.000Z") == T0
    assert parse_time(None, int(T0.timestamp() * 1e9)) == T0
    assert parse_time("not a time") is None
