"""``usage_stats.costs_for_users`` must price at the same GRAIN as the
per-user drill-down, not merely with the same arithmetic.

The adoption leaderboard prices a whole page in one read per grain. The
per-user drill-down (``token_totals``) prefers the ``usage_turns`` split
whenever that ledger accounts for exactly the tokens the session summaries
report, and falls back to the summaries — one ``primary_model`` per session —
when it does not. A bulk path that only ever read the summaries would report
a different dollar figure for the same user in the same window as soon as one
of their sessions spanned two models, and
``test_adoption_leaderboard_prices_the_user_like_the_drill_down`` could not
catch it: ``usage_turns`` is Postgres-only, so on the default backend both
sides collapse to the summary grain and agree trivially.

These tests drive the reconciliation directly, with both repository reads
faked, so the rule is asserted without a Postgres server.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.services import usage_stats
from src.repository_errors import RequiresPostgresBackend

SINCE = datetime.now(timezone.utc) - timedelta(days=30)

#: Distinctly-priced models, so a grain mistake moves the figure instead of
#: cancelling out. Both are exact keys in the price table rather than invented
#: ids — an unknown model prices at the most expensive tier, which would make
#: every model here cost the same and the assertions vacuous.
CHEAP = "claude-haiku-4-5"
DEAR = "claude-sonnet-5"


@pytest.fixture(autouse=True)
def _check_the_models_actually_differ():
    tokens = {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_creation": 0}
    assert usage_stats.price(CHEAP, tokens) != usage_stats.price(DEAR, tokens), (
        "the fixture models must be priced differently or these tests prove nothing"
    )


def _summary(user_id, model, input_tokens):
    return {
        "user_id": user_id,
        "model": model,
        "input": input_tokens,
        "output": 0,
        "cache_read": 0,
        "cache_creation": 0,
        "sessions": 1,
    }


def _turn(user_id, model, input_tokens):
    return {
        "user_id": user_id,
        "model": model,
        "input_tokens": input_tokens,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_creation_tokens": 0,
        "turns": 1,
    }


def _fake_reads(monkeypatch, summary_rows, turn_rows):
    """Point both bulk reads at fixed rows. ``turn_rows=None`` stands for a
    backend with no ``usage_turns`` table (DuckDB app-state, frozen under A3)."""

    class _Usage:
        def tokens_by_model_for_users(self, since, user_ids):
            assert since == SINCE
            return [r for r in summary_rows if r["user_id"] in set(user_ids)]

    class _Turns:
        def totals_by_model_for_users(self, since, user_ids):
            if turn_rows is None:
                raise RequiresPostgresBackend("usage_turns")
            assert since == SINCE
            return [r for r in turn_rows if r["user_id"] in set(user_ids)]

    monkeypatch.setattr(usage_stats, "usage_repo", lambda: _Usage())
    monkeypatch.setattr(usage_stats, "usage_turns_repo", lambda: _Turns())


def test_a_reconciling_ledger_is_priced_at_the_turn_grain(monkeypatch):
    """The regression this exists for: one session, two models inside it.

    The summary knows only the session's `primary_model`, so it prices all
    100k tokens as cheap. The ledger splits them 50/50 across a cheap and a
    dear model and accounts for exactly the same 100k — so it is the better
    answer, and it is the one the drill-down would give.
    """
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", CHEAP, 100_000)],
        turn_rows=[_turn("u1", CHEAP, 50_000), _turn("u1", DEAR, 50_000)],
    )
    expected = usage_stats.price(CHEAP, {"input": 50_000, "output": 0, "cache_read": 0, "cache_creation": 0}) + (
        usage_stats.price(DEAR, {"input": 50_000, "output": 0, "cache_read": 0, "cache_creation": 0})
    )
    summary_only = usage_stats.price(CHEAP, {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0})

    got = usage_stats.costs_for_users(["u1"], SINCE)

    assert got["u1"] == pytest.approx(expected)
    assert got["u1"] != pytest.approx(summary_only), (
        "pricing the summary's single primary_model is the bug — the two "
        "figures must be distinguishable or this test proves nothing"
    )


def test_a_ledger_that_does_not_account_for_the_tokens_is_not_used(monkeypatch):
    """The two aggregates window differently — summaries on a session's
    `started_at`, the ledger on each turn's `occurred_at` — so a session that
    began before the window and took a turn inside it makes them disagree
    legitimately. Pricing the ledger there would report a number the token
    column beside it does not support."""
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", CHEAP, 100_000)],
        turn_rows=[_turn("u1", DEAR, 30_000)],
    )
    got = usage_stats.costs_for_users(["u1"], SINCE)
    assert got["u1"] == pytest.approx(
        usage_stats.price(CHEAP, {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0})
    )


def test_reconciliation_is_decided_per_user_not_per_page(monkeypatch):
    """One user's ledger reconciling says nothing about the next one's, and a
    page-wide decision would price a whole leaderboard off one row's luck."""
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("ok", CHEAP, 100_000), _summary("bad", CHEAP, 100_000)],
        turn_rows=[
            _turn("ok", CHEAP, 50_000),
            _turn("ok", DEAR, 50_000),
            _turn("bad", DEAR, 1),
        ],
    )
    got = usage_stats.costs_for_users(["ok", "bad"], SINCE)

    half = {"input": 50_000, "output": 0, "cache_read": 0, "cache_creation": 0}
    whole = {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0}
    assert got["ok"] == pytest.approx(usage_stats.price(CHEAP, half) + usage_stats.price(DEAR, half))
    assert got["bad"] == pytest.approx(usage_stats.price(CHEAP, whole))


def test_a_user_with_no_turn_rows_at_all_keeps_the_summary_price(monkeypatch):
    """An empty ledger for a user is "nothing recorded", not "spent nothing" —
    it must not reconcile a non-zero summary down to zero."""
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", DEAR, 100_000)],
        turn_rows=[_turn("other", CHEAP, 100_000)],
    )
    got = usage_stats.costs_for_users(["u1"], SINCE)
    assert got["u1"] == pytest.approx(
        usage_stats.price(DEAR, {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0})
    )
    assert got["u1"] > 0


def test_a_duckdb_instance_prices_from_the_summaries_and_does_not_fail(monkeypatch):
    """`usage_turns` is PG-only under the A3 ratchet. A DuckDB instance must
    issue exactly the one summary read it always did and keep the grain it has
    always had — never surface `RequiresPostgresBackend` out of a dashboard."""
    _fake_reads(monkeypatch, summary_rows=[_summary("u1", CHEAP, 100_000)], turn_rows=None)
    got = usage_stats.costs_for_users(["u1"], SINCE)
    assert got["u1"] == pytest.approx(
        usage_stats.price(CHEAP, {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0})
    )


def test_a_turn_read_that_raises_falls_back_instead_of_500ing(monkeypatch):
    """Telemetry being unavailable must not take the leaderboard with it."""

    class _Usage:
        def tokens_by_model_for_users(self, since, user_ids):
            return [_summary("u1", CHEAP, 100_000)]

    class _Turns:
        def totals_by_model_for_users(self, since, user_ids):
            raise RuntimeError("ledger unreachable")

    monkeypatch.setattr(usage_stats, "usage_repo", lambda: _Usage())
    monkeypatch.setattr(usage_stats, "usage_turns_repo", lambda: _Turns())

    got = usage_stats.costs_for_users(["u1"], SINCE)
    assert got["u1"] == pytest.approx(
        usage_stats.price(CHEAP, {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0})
    )


def test_a_row_with_no_user_id_is_dropped_rather_than_keyed_on_none(monkeypatch):
    """Cost is keyed on `users.id`; a legacy row with no id has no user to
    attribute spend to, and must not become a `None` key the caller would
    happily look up."""
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", CHEAP, 10), {**_summary("u1", CHEAP, 999), "user_id": None}],
        turn_rows=[],
    )
    got = usage_stats.costs_for_users(["u1"], SINCE)
    assert set(got) == {"u1"}
    assert got["u1"] == pytest.approx(
        usage_stats.price(CHEAP, {"input": 10, "output": 0, "cache_read": 0, "cache_creation": 0})
    )


def test_an_empty_page_reads_nothing(monkeypatch):
    def _boom():
        raise AssertionError("an empty page must not query at all")

    monkeypatch.setattr(usage_stats, "usage_repo", _boom)
    monkeypatch.setattr(usage_stats, "usage_turns_repo", _boom)
    assert usage_stats.costs_for_users([], SINCE) == {}


def test_a_coincidental_reconciliation_is_reproduced_not_corrected(monkeypatch):
    """Pins a KNOWN flaw as deliberate, because correcting it here alone
    would be the worse bug.

    The two aggregates select different populations: summaries window on a
    session's `started_at`, the ledger on each turn's `occurred_at`. So a
    windowed session whose turns were never backfilled can be balanced by an
    unrelated older session's turn that happened to land inside the window —
    the totals agree, the reconciliation passes, and the split priced belongs
    to the wrong session (Devin Review on #2520).

    `token_totals`, which the per-user drill-down calls, does exactly this on
    `main`. Fixing only the leaderboard would make the two surfaces disagree
    about one user's cost in one window, which is the defect the
    reconciliation exists to prevent. So the flaw is reproduced, and this test
    is what stops someone "fixing" one side in isolation: the sound version
    joins turns to their summary sessions and has to move both surfaces in one
    change.
    """
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", CHEAP, 100_000)],
        turn_rows=[_turn("u1", DEAR, 100_000)],
    )
    got = usage_stats.costs_for_users(["u1"], SINCE)
    whole = {"input": 100_000, "output": 0, "cache_read": 0, "cache_creation": 0}

    assert got["u1"] == pytest.approx(usage_stats.price(DEAR, whole)), (
        "equal totals reconcile, so the turn split is used — the same answer the drill-down gives, right or wrong"
    )
    assert got["u1"] != pytest.approx(usage_stats.price(CHEAP, whole))


def test_a_user_with_unpriced_usage_has_no_leaderboard_cost(monkeypatch):
    _fake_reads(
        monkeypatch,
        summary_rows=[_summary("u1", CHEAP, 100_000), _summary("u1", "gpt-6-luna", 100_000)],
        turn_rows=[],
    )
    assert "u1" not in usage_stats.costs_for_users(["u1"], SINCE)
