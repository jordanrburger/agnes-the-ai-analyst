from datetime import UTC, datetime, timedelta

import pytest

from app.services import usage_stats
from src.llm_pricing import aggregate_cost_usd

SINCE = datetime.now(UTC) - timedelta(days=30)
CHEAP = "claude-haiku-4-5"
DEAR = "claude-sonnet-5"
TIERED = "claude-haiku-5-5"


def _group(user_id, session, day, model, input_tokens, basis="turn", long_input=0):
    return {
        "user_id": user_id,
        "session": session,
        "day": day,
        "model": model,
        "basis": basis,
        "turns": 1 if basis == "turn" else None,
        "input": input_tokens,
        "output": 0,
        "cache_read": 0,
        "cache_creation": 0,
        "long_prompt": {"input": long_input, "output": 0, "cache_read": 0, "cache_creation": 0},
    }


def _serve(monkeypatch, rows):
    class _Usage:
        def activity_token_groups(self, since, user_ids=None, until=None):
            return [r for r in rows if user_ids is None or r["user_id"] in user_ids]

    monkeypatch.setattr(usage_stats, "usage_repo", lambda: _Usage())


def test_only_the_calls_that_crossed_the_long_prompt_tier_are_priced_at_it(monkeypatch):
    _serve(
        monkeypatch,
        [
            _group("u1", "s1", "2026-10-01", TIERED, 300_000, long_input=150_000),
            _group("u1", "s1", "2026-10-02", TIERED, 120_000),
            _group("u1", "s1", "2026-10-02", DEAR, 10_000),
        ],
    )
    want = (
        aggregate_cost_usd(model=TIERED, input_tokens=150_000, long_prompt_input_tokens=150_000)
        + aggregate_cost_usd(model=TIERED, input_tokens=270_000)
        + aggregate_cost_usd(model=DEAR, input_tokens=10_000)
    )

    assert usage_stats.usage_by_user(["u1"], SINCE)["u1"]["cost_usd"] == pytest.approx(want)
    assert usage_stats.cost_usd_for_user("u1", 30) == pytest.approx(want)
    totals = usage_stats.token_totals("u1", 30)
    assert totals["cost_usd"] == pytest.approx(want)
    assert {r["model"]: (r["sessions"], r["turns"]) for r in totals["by_model"]} == {TIERED: (None, 2), DEAR: (None, 1)}


def test_a_model_row_with_a_summary_contribution_reports_the_session_grain(monkeypatch):
    _serve(
        monkeypatch,
        [
            _group("u1", "s1", "2026-10-01", CHEAP, 10),
            _group("u1", "s2", "2026-10-01", CHEAP, 20, basis="session"),
            _group("u1", "s3", "2026-10-02", None, 0, basis="span"),
            _group("u1", "s4", "2026-10-02", None, 5, basis="session"),
        ],
    )
    totals = usage_stats.token_totals("u1", 30)

    assert [(r["model"], r["sessions"], r["turns"], r["grain"]) for r in totals["by_model"]] == [
        (CHEAP, 2, None, "session"),
        ("(unknown)", 1, None, "session"),
    ]
    assert totals["sessions"] == 4
    assert totals["tokens_source"] == "mixed"
    assert [(d["day"], d["sessions"], d["total"]) for d in usage_stats.tokens_view("u1", 30)["daily"]] == [
        ("2026-10-01", 2, 30),
        ("2026-10-02", 2, 5),
    ]


def test_instance_cost_is_the_sum_of_every_users_cost(monkeypatch):
    _serve(
        monkeypatch,
        [
            _group("u1", "s1", "2026-10-01", CHEAP, 123_457),
            _group("u2", "s2", "2026-10-01", DEAR, 98_765, basis="session"),
            _group("u2", "s3", "2026-10-03", CHEAP, 3),
        ],
    )
    per_user = usage_stats.usage_by_user(["u1", "u2"], SINCE).values()

    assert usage_stats.cost_usd_for_user(None, 30) == pytest.approx(usage_stats.summed_cost(per_user), abs=1e-6)


def test_a_user_with_unpriced_usage_has_no_cost(monkeypatch):
    _serve(
        monkeypatch,
        [_group("u1", "s1", "2026-10-01", CHEAP, 100), _group("u1", "s1", "2026-10-01", "gpt-6-luna", 100)],
    )
    assert usage_stats.summed_cost(usage_stats.usage_by_user(["u1"], SINCE).values()) is None
    assert usage_stats.cost_usd_for_user("u1", 30) is None


def test_an_empty_page_reads_nothing(monkeypatch):
    def _boom():
        raise AssertionError("an empty page must not query at all")

    monkeypatch.setattr(usage_stats, "usage_repo", _boom)
    assert usage_stats.usage_by_user([], SINCE) == {}
    assert usage_stats.summed_cost([]) == 0
