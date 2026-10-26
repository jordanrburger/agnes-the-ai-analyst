"""Cross-engine contract tests for the usage repository.

Targets: UsageRepository (DuckDB) / UsagePgRepository (Postgres).
Parametrises over [DuckDB impl, Postgres impl]; identical inputs must
produce identical outputs from both engines.

Follows the fixture pattern in test_rbac_contract.py: DuckDB uses
_ensure_schema; PG runs the alembic ladder to head. Seeding goes through
the repo's own write methods (upsert_summary / upsert_events).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

# ---------------------------------------------------------------------------
# repo construction helpers — one per backend
# ---------------------------------------------------------------------------


def _make_duckdb_repo(tmp_path):
    from src.db import _ensure_schema
    from src.duckdb_conn import _open_duckdb
    from src.repositories.usage import UsageRepository

    conn = _open_duckdb(str(tmp_path / "duck.duckdb"))
    _ensure_schema(conn)
    return UsageRepository(conn), conn


def _make_pg_repo(pg_engine, monkeypatch):
    monkeypatch.setenv("AGNES_DB_URL", str(pg_engine.url))
    from src import db_pg

    db_pg.dispose()
    engine = db_pg.get_engine()

    from src.repositories.usage_pg import UsagePgRepository

    return UsagePgRepository(engine), None


@pytest.fixture(params=["duckdb", "pg"])
def usage_repo(request, tmp_path, monkeypatch):
    """Yields ``(repo, raw_conn_or_None, backend)`` for both backends."""
    backend = request.param
    if backend == "duckdb":
        repo, conn = _make_duckdb_repo(tmp_path)
        yield repo, conn, backend
        if conn is not None:
            conn.close()
    else:
        repo, _ = _make_pg_repo(request.getfixturevalue("pg_engine_at_head"), monkeypatch)
        yield repo, None, backend


# ---------------------------------------------------------------------------
# seeding helpers
# ---------------------------------------------------------------------------


def _seed_summary(
    repo,
    *,
    session_file,
    username,
    session_id=None,
    user_id=None,
    started_at,
    primary_model="claude-x",
    input_tokens=0,
    output_tokens=0,
    cache_read_tokens=0,
    cache_creation_tokens=0,
    tool_calls=0,
    tool_errors=0,
    mcp_calls=0,
    subagent_dispatches=0,
    user_messages=0,
    distinct_tools=0,
    active_seconds=10,
    wall_seconds=20,
    ended_at=None,
):
    repo.upsert_summary(
        {
            "session_file": session_file,
            # The id the transcript's own turns carry. An exported chat file
            # is named `chat-<that id>.jsonl`, which is the signature the
            # surface filter tests — so a test that wants a chat export must
            # pass the matching id, not inherit the filename.
            "session_id": session_id or session_file.rsplit("/", 1)[-1].removesuffix(".jsonl"),
            "username": username,
            "user_id": user_id,
            "started_at": started_at,
            "ended_at": ended_at or started_at,
            "active_seconds": active_seconds,
            "wall_seconds": wall_seconds,
            "user_messages": user_messages,
            "tool_calls": tool_calls,
            "tool_errors": tool_errors,
            "mcp_calls": mcp_calls,
            "subagent_dispatches": subagent_dispatches,
            "distinct_tools": distinct_tools,
            "primary_model": primary_model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cache_read_tokens": cache_read_tokens,
            "cache_creation_tokens": cache_creation_tokens,
        },
        processor_version=1,
    )


def _seed_event(repo, *, event_id, username, session_file, occurred_at, tool_name="Read", user_id=None):
    repo.upsert_events(
        [
            {
                "id": event_id,
                "session_id": session_file.rsplit("/", 1)[-1],
                "session_file": session_file,
                "username": username,
                "event_type": "tool",
                "tool_name": tool_name,
                "is_error": False,
                "source": "curated",
                "occurred_at": occurred_at,
                "user_id": user_id,
            }
        ],
        processor_version=1,
    )


def _seed_processor_state(repo, processor_name, session_file="ps/s.jsonl"):
    """Seed a session_processor_state checkpoint via that repo's own
    mark_processed UPSERT (it knows the full schema, incl. NOT NULL columns).
    reset_all's clear_processors path deletes these rows, so the contract test
    needs a real row to delete."""
    if hasattr(repo, "conn"):  # DuckDB
        from src.repositories.session_processor_state import (
            SessionProcessorStateRepository,
        )

        sps = SessionProcessorStateRepository(repo.conn)
    else:  # Postgres
        from src.repositories.session_processor_state_pg import (
            SessionProcessorStatePgRepository,
        )

        sps = SessionProcessorStatePgRepository(repo._engine)
    sps.mark_processed(
        processor_name=processor_name,
        session_file=session_file,
        username="seed",
        items_count=0,
        file_hash="h",
    )


# ---------------------------------------------------------------------------
# usage_session_summary schema + upsert stability (index-corruption hotfix,
# 2026-07-20)
# ---------------------------------------------------------------------------


def test_usage_session_summary_has_no_secondary_indexes(usage_repo):
    """The 3 non-unique secondary indexes on usage_session_summary
    (idx_usage_session_user, idx_usage_session_started,
    idx_usage_session_user_id) were dropped — DuckDB v94 / the matching
    Alembic revision: a corrupt entry in one of them, rewritten by
    upsert_summary's ON CONFLICT DO UPDATE on every re-process tick, was
    invalidating the whole DuckDB connection. session_file (the PRIMARY
    KEY) remains the only index-backed constraint on either engine."""
    repo, conn, backend = usage_repo
    if backend == "duckdb":
        names = {
            r[0]
            for r in conn.execute(
                "SELECT index_name FROM duckdb_indexes WHERE table_name='usage_session_summary'"
            ).fetchall()
        }
    else:
        with repo._engine.connect() as c:
            names = {
                r[0]
                for r in c.execute(
                    sa.text("SELECT indexname FROM pg_indexes WHERE tablename='usage_session_summary'")
                ).fetchall()
            }
    for idx in ("idx_usage_session_user", "idx_usage_session_started", "idx_usage_session_user_id"):
        assert idx not in names, f"{idx} must have been dropped, found in {names}"


def test_upsert_summary_reprocessing_same_session_file_is_stable(usage_repo):
    """Re-processing the same session_file (the steady-state usage
    session-processor tick) must succeed repeatedly and leave the row
    correct — the scenario that used to force an ART index delete+insert
    on username/user_id/started_at every ~10 minutes."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="reprocess/s1.jsonl",
        username="ivan",
        user_id="uid-ivan",
        started_at=now,
        tool_calls=1,
    )
    # Re-process repeatedly with growing counters — same session_file each time.
    for i in range(2, 5):
        _seed_summary(
            repo,
            session_file="reprocess/s1.jsonl",
            username="ivan",
            user_id="uid-ivan",
            started_at=now,
            tool_calls=i,
        )

    rows = repo.list_sessions_for_user_admin(user_id="uid-ivan", username="ivan")
    assert len(rows) == 1
    assert rows[0]["session_file"] == "reprocess/s1.jsonl"
    assert rows[0]["tool_calls"] == 4


def test_upsert_summary_backfills_late_resolved_identity(usage_repo):
    """A session first processed before its user account is resolvable is
    written with username=<dir_name>, user_id=NULL. When the file is later
    appended and re-processed after the account exists, the DO UPDATE must
    upgrade username/user_id to the resolved identity (late-resolution
    backfill). Removing those columns from the DO UPDATE SET would regress
    this (Devin review, PR #943), so it is locked in here on both engines."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    # First pass: identity not yet resolvable.
    _seed_summary(
        repo,
        session_file="backfill/s1.jsonl",
        username="dir-uuid-1",
        user_id=None,
        started_at=now,
        tool_calls=1,
    )
    # Second pass (same session_file) once the account is resolved.
    _seed_summary(
        repo,
        session_file="backfill/s1.jsonl",
        username="resolved-user",
        user_id="uid-resolved",
        started_at=now,
        tool_calls=2,
    )
    # The row now carries the resolved identity...
    resolved = repo.list_sessions_for_user_admin(user_id="uid-resolved", username="resolved-user")
    assert len(resolved) == 1
    assert resolved[0]["session_file"] == "backfill/s1.jsonl"
    assert resolved[0]["tool_calls"] == 2
    # ...and no longer matches the pre-resolution placeholder identity.
    stale = repo.list_sessions_for_user_admin(user_id="uid-does-not-exist", username="dir-uuid-1")
    assert len(stale) == 0


def test_count_events(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    assert repo.count_events() == 0
    _seed_event(repo, event_id="e1", username="alice", session_file="alice/s1.jsonl", occurred_at=now)
    _seed_event(repo, event_id="e2", username="alice", session_file="alice/s1.jsonl", occurred_at=now)
    assert repo.count_events() == 2


def test_reset_all_zeroes_tables_and_returns_counts(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="bob/s1.jsonl", username="bob", user_id="uid-bob", started_at=now)
    _seed_summary(repo, session_file="bob/s2.jsonl", username="bob", user_id="uid-bob", started_at=now)
    _seed_event(repo, event_id="r1", username="bob", session_file="bob/s1.jsonl", occurred_at=now)

    counts = repo.reset_all()
    # All five usage tables are reported.
    assert set(counts.keys()) == {
        "events",
        "session_summary",
        "tool_daily",
        "marketplace_item_daily",
        "marketplace_item_window",
    }
    assert counts["events"] == 1
    assert counts["session_summary"] == 2
    assert counts["tool_daily"] == 0
    assert counts["marketplace_item_daily"] == 0
    assert counts["marketplace_item_window"] == 0

    # Everything is gone.
    assert repo.count_events() == 0
    assert repo.list_sessions_for_user_self("uid-bob") == []


def test_reset_all_clear_processors_clears_state_and_usage_together(usage_repo):
    """clear_processors deletes the matching session_processor_state rows in the
    SAME transaction as the usage tables (the reprocess_usage atomicity fix),
    scoped to the named processors only."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_event(repo, event_id="e1", username="bob", session_file="bob/s1.jsonl", occurred_at=now)
    _seed_processor_state(repo, "usage", "bob/s1.jsonl")
    _seed_processor_state(repo, "verification", "bob/s1.jsonl")  # must survive

    counts = repo.reset_all(clear_processors=["usage", "marketplace_rollup_30d"])
    # Only the 'usage' checkpoint matched (verification untouched, rollup absent).
    assert counts["state_rows"] == 1
    assert counts["events"] == 1
    assert repo.count_events() == 0


def test_reset_all_without_clear_processors_omits_state_rows(usage_repo):
    """Default reset_all (no clear_processors) keeps its original 5-key shape —
    no state_rows key — so existing callers/tests are unaffected."""
    repo, _, _ = usage_repo
    counts = repo.reset_all()
    assert "state_rows" not in counts


def test_list_sessions_for_user_admin_filters_on_user_id_or_username(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    # Matches via user_id.
    _seed_summary(repo, session_file="u/s1.jsonl", username="legacyname", user_id="uid-1", started_at=now)
    # Matches via username.
    _seed_summary(repo, session_file="u/s2.jsonl", username="carol", user_id="other", started_at=now)
    # No match.
    _seed_summary(repo, session_file="u/s3.jsonl", username="nobody", user_id="zzz", started_at=now)

    rows = repo.list_sessions_for_user_admin(user_id="uid-1", username="carol")
    files = {r["session_file"] for r in rows}
    assert files == {"u/s1.jsonl", "u/s2.jsonl"}
    # 11-column shape.
    assert set(rows[0].keys()) == {
        "session_file",
        "session_id",
        "started_at",
        "ended_at",
        "active_seconds",
        "wall_seconds",
        "tool_calls",
        "tool_errors",
        "mcp_calls",
        "subagent_dispatches",
        "primary_model",
    }


def test_list_sessions_for_user_self_filters_on_user_id_only(usage_repo):
    """The self list is keyed on the account id. Since v60 ``username`` holds
    the display email, so a row is the caller's iff its ``user_id`` matches —
    a same-email row belonging to another account must not leak, and a row
    whose username was written under a different display value still shows."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="d/s1.jsonl", username="dave@example.com", user_id="uid-x", started_at=now)
    # Same display email, DIFFERENT account — must NOT appear.
    _seed_summary(repo, session_file="d/s2.jsonl", username="dave@example.com", user_id="uid-other", started_at=now)
    # Same account, stale display name (pre-v60 dir-name fallback) — must appear.
    _seed_summary(repo, session_file="d/s3.jsonl", username="dave", user_id="uid-x", started_at=now)

    rows = repo.list_sessions_for_user_self("uid-x")
    files = {r["session_file"] for r in rows}
    assert files == {"d/s1.jsonl", "d/s3.jsonl"}
    # 16-column shape.
    assert set(rows[0].keys()) == {
        "session_file",
        "session_id",
        "started_at",
        "ended_at",
        "active_seconds",
        "wall_seconds",
        "user_messages",
        "tool_calls",
        "tool_errors",
        "mcp_calls",
        "subagent_dispatches",
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
        "primary_model",
    }


def test_get_session_summary_projects_the_token_counters_on_both_backends(usage_repo):
    """TCRD-222 widened `get_session_summary`'s projection on both repos, but
    each backend spells its own column tuple AND its own SQL string. A test
    that only greps `_SESSION_COLS` for the names passes while a query that
    forgot to SELECT them returns short — and the behavioural test that came
    with that change runs on DuckDB only. This drives both engines through
    the same assertion, which is the point of this file.
    """
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="tk/s1.jsonl",
        username="tok",
        user_id="user-42",
        started_at=now,
        input_tokens=100,
        output_tokens=200,
        cache_read_tokens=300,
        cache_creation_tokens=400,
    )

    row = repo.get_session_summary("tk/s1.jsonl")
    assert row is not None
    assert row["input_tokens"] == 100
    assert row["output_tokens"] == 200
    assert row["cache_read_tokens"] == 300
    assert row["cache_creation_tokens"] == 400
    # The transcript viewer's activity-timeline link needs the resolved
    # users.id — same widened-projection seam as the token counters above.
    assert row["user_id"] == "user-42"


def test_tool_call_totals_include_mcp_and_subagent_on_both_backends(usage_repo):
    """A session whose work is mostly MCP tools used to render as
    "Tool calls: 2, Errors: 15" — `tool_calls` counts only native tool_use
    events while `tool_errors` counts `is_error` across ALL call kinds. Every
    admin read surface now reports the full call count (native + MCP +
    subagent): the detail projection carries the breakdown columns, the KPI
    total and the `tool_calls` sort key sum all three.
    """
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="mc/s1.jsonl",
        username="mcp-heavy",
        # The self listing keys on `user_id`, not `username` (v60 moved the
        # display email into `username`; see list_sessions_for_user_self), so
        # the row needs one or the self-view assertion below reads an empty
        # list rather than the breakdown it is checking for.
        user_id="mcp-heavy",
        started_at=now,
        tool_calls=2,
        mcp_calls=18,
        subagent_dispatches=1,
        tool_errors=15,
    )
    _seed_summary(
        repo,
        session_file="mc/s2.jsonl",
        username="native-only",
        started_at=now,
        tool_calls=5,
    )

    row = repo.get_session_summary("mc/s1.jsonl")
    assert row is not None
    assert row["tool_calls"] == 2
    assert row["mcp_calls"] == 18
    assert row["subagent_dispatches"] == 1

    kpis = repo.sessions_kpis({"since": now - timedelta(days=1)})
    assert kpis["tool_calls_total"] == 2 + 18 + 1 + 5
    assert kpis["tool_errors_total"] == 15

    # Sorting by "tool_calls" orders by the TOTAL (21 vs 5), not the
    # native-only count (2 vs 5).
    rows = repo.sessions_list(
        {"since": now - timedelta(days=1)},
        sort_col="tool_calls",
        direction="DESC",
        limit=10,
        offset=0,
    )
    files = [r["session_file"] for r in rows]
    assert files.index("mc/s1.jsonl") < files.index("mc/s2.jsonl")

    # The per-user admin/self listings carry the breakdown columns too.
    admin_rows = repo.list_sessions_for_user_admin(user_id="none", username="mcp-heavy")
    assert admin_rows and admin_rows[0]["mcp_calls"] == 18
    assert admin_rows[0]["subagent_dispatches"] == 1
    self_rows = repo.list_sessions_for_user_self("mcp-heavy")
    assert self_rows and self_rows[0]["mcp_calls"] == 18
    assert self_rows[0]["subagent_dispatches"] == 1


def test_sessions_listing_carries_the_token_counters_on_both_backends(usage_repo):
    """Same seam, the other widened projection: the admin session LIST reads
    `_SESSION_COLS`, so a backend that lists the column but never selects it
    would render an empty token cell rather than fail."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="tk/s2.jsonl",
        username="tok2",
        started_at=now,
        input_tokens=7,
        output_tokens=11,
        cache_read_tokens=13,
        cache_creation_tokens=17,
    )

    rows = repo.sessions_list(
        {"since": now - timedelta(days=1), "username": "tok2"},
        sort_col="started_at",
        direction="desc",
        limit=10,
        offset=0,
    )
    assert rows, "seeded session must be listed"
    row = next(r for r in rows if r["session_file"] == "tk/s2.jsonl")
    assert row["input_tokens"] == 7
    assert row["output_tokens"] == 11
    assert row["cache_read_tokens"] == 13
    assert row["cache_creation_tokens"] == 17


def test_sessions_listing_puts_sessions_without_a_start_last_and_pages_stably(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    for name in ("e/b.jsonl", "e/a.jsonl"):
        _seed_summary(repo, session_file=name, username="empty", started_at=None)
    _seed_summary(repo, session_file="e/real.jsonl", username="empty", started_at=now)

    def page(offset):
        return [
            r["session_file"]
            for r in repo.sessions_list(
                {"since": now - timedelta(days=1), "anchor": "uploaded", "username": "empty"},
                sort_col="started_at",
                direction="desc",
                limit=2,
                offset=offset,
            )
        ]

    assert page(0) + page(2) == ["e/real.jsonl", "e/a.jsonl", "e/b.jsonl"]


def test_tokens_totals_and_by_model(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="t/s1.jsonl",
        username="erin@example.com",
        user_id="uid-erin",
        started_at=now,
        primary_model="claude-a",
        input_tokens=10,
        output_tokens=20,
        cache_read_tokens=3,
        cache_creation_tokens=2,
    )
    _seed_summary(
        repo,
        session_file="t/s2.jsonl",
        username="erin@example.com",
        user_id="uid-erin",
        started_at=now,
        primary_model="claude-b",
        input_tokens=100,
        output_tokens=200,
        cache_read_tokens=0,
        cache_creation_tokens=0,
    )

    totals = repo.tokens_totals("uid-erin")
    assert totals["input"] == 110
    assert totals["output"] == 220
    assert totals["cache_read"] == 3
    assert totals["cache_creation"] == 2
    assert totals["total"] == 335
    assert totals["sessions"] == 2

    by_model = repo.tokens_by_model("uid-erin")
    # Ordered by total desc → claude-b (300) first, claude-a (35) second.
    assert [m["model"] for m in by_model] == ["claude-b", "claude-a"]
    assert by_model[0]["total"] == 300
    assert by_model[1]["total"] == 35


def test_tokens_top_sessions_orders_by_total(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="ts/small.jsonl",
        username="frank@example.com",
        user_id="uid-frank",
        started_at=now,
        input_tokens=1,
        output_tokens=1,
    )
    _seed_summary(
        repo,
        session_file="ts/big.jsonl",
        username="frank@example.com",
        user_id="uid-frank",
        started_at=now,
        input_tokens=1000,
        output_tokens=1000,
    )

    top = repo.tokens_top_sessions("uid-frank", limit=10)
    assert top[0]["session_file"] == "ts/big.jsonl"
    assert top[0]["total"] == 2000
    assert top[1]["session_file"] == "ts/small.jsonl"
    # limit is honored.
    assert len(repo.tokens_top_sessions("uid-frank", limit=1)) == 1


def test_tokens_daily_series_window(usage_repo):
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="ds/s1.jsonl",
        username="grace@example.com",
        user_id="uid-grace",
        started_at=now,
        input_tokens=5,
        output_tokens=5,
    )

    series = repo.tokens_daily_series("uid-grace", days=30)
    assert len(series) == 1
    assert series[0]["total"] == 10
    assert series[0]["sessions"] == 1


def test_tokens_daily_series_filters_user_id_and_days(usage_repo):
    """Pins the user_id + days predicates: an old same-user row (outside the
    window) and a current other-user row must both be excluded, so the series
    reflects only the requested user's in-window totals."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="ds/current.jsonl",
        username="grace@example.com",
        user_id="uid-grace",
        started_at=now - timedelta(days=5),
        input_tokens=5,
        output_tokens=5,
    )
    _seed_summary(
        repo,
        session_file="ds/old.jsonl",
        username="grace@example.com",
        user_id="uid-grace",
        started_at=now - timedelta(days=45),
        input_tokens=500,
        output_tokens=500,
    )
    _seed_summary(
        repo,
        session_file="ds/other.jsonl",
        username="heidi@example.com",
        user_id="uid-heidi",
        started_at=now - timedelta(days=5),
        input_tokens=50,
        output_tokens=50,
    )

    series = repo.tokens_daily_series("uid-grace", days=30)
    assert len(series) == 1
    assert series[0]["total"] == 10
    assert series[0]["sessions"] == 1


def test_self_reads_ignore_the_username_column(usage_repo):
    """All five self-scoped reads key on ``user_id``. A row carrying the
    caller's display email under a DIFFERENT account id must be invisible to
    every one of them — otherwise the /me/activity panels would attribute
    another account's tokens to the caller."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="mine/s1.jsonl",
        username="ivan@example.com",
        user_id="uid-ivan",
        started_at=now,
        input_tokens=10,
        output_tokens=20,
    )
    _seed_summary(
        repo,
        session_file="theirs/s1.jsonl",
        username="ivan@example.com",  # same display email, other account
        user_id="uid-impostor",
        started_at=now,
        input_tokens=9999,
        output_tokens=9999,
    )

    assert [r["session_file"] for r in repo.list_sessions_for_user_self("uid-ivan")] == ["mine/s1.jsonl"]
    totals = repo.tokens_totals("uid-ivan")
    assert totals["total"] == 30
    assert totals["sessions"] == 1
    assert [s["session_file"] for s in repo.tokens_top_sessions("uid-ivan")] == ["mine/s1.jsonl"]
    assert sum(m["total"] for m in repo.tokens_by_model("uid-ivan")) == 30
    assert sum(d["total"] for d in repo.tokens_daily_series("uid-ivan", days=30)) == 30


def test_self_reads_drop_legacy_rows_without_user_id(usage_repo):
    """Rows written before the v45 ``user_id`` column carry NULL there and are
    NOT backfilled: they simply fall out of the caller's own views. They stay
    reachable through the admin variant, which also matches on ``username``."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="uid-judy/current.jsonl",
        username="judy@example.com",
        user_id="uid-judy",
        started_at=now,
        input_tokens=10,
        output_tokens=20,
    )
    _seed_summary(
        repo,
        session_file="judy/legacy.jsonl",
        username="judy@example.com",
        user_id=None,
        started_at=now,
        input_tokens=500,
        output_tokens=500,
    )

    assert [r["session_file"] for r in repo.list_sessions_for_user_self("uid-judy")] == ["uid-judy/current.jsonl"]
    totals = repo.tokens_totals("uid-judy")
    assert totals["total"] == 30
    assert totals["sessions"] == 1
    assert [s["session_file"] for s in repo.tokens_top_sessions("uid-judy")] == ["uid-judy/current.jsonl"]
    assert sum(d["total"] for d in repo.tokens_daily_series("uid-judy", days=30)) == 30

    # No backfill — but the admin view still finds the orphan by username.
    admin_files = {
        r["session_file"] for r in repo.list_sessions_for_user_admin(user_id="uid-judy", username="judy@example.com")
    }
    assert admin_files == {"uid-judy/current.jsonl", "judy/legacy.jsonl"}


def test_delete_older_than_removes_only_events_before_cutoff(usage_repo):
    """Pins the retention prune semantics behind POST /api/admin/telemetry/prune:
    rows older than the cutoff are deleted, recent rows survive, and the
    returned count is the number actually removed — on both backends (guards the
    dialect-specific interval arithmetic)."""
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    _seed_event(
        repo, event_id="old", username="alice", session_file="retention/old.jsonl", occurred_at=now - timedelta(days=40)
    )
    _seed_event(
        repo,
        event_id="recent",
        username="alice",
        session_file="retention/recent.jsonl",
        occurred_at=now - timedelta(days=5),
    )

    assert repo.delete_older_than(30) == 1
    assert repo.count_events() == 1
    # Idempotent: nothing left older than the cutoff.
    assert repo.delete_older_than(30) == 0


def _event_ids(repo) -> set[str]:
    cols, rows = repo.export_events({})
    return {row[cols.index("id")] for row in rows}


def _seed_aged_events(repo, *ages_in_days: tuple[str, int]) -> None:
    now = datetime.now(UTC)
    for event_id, days_old in ages_in_days:
        _seed_event(
            repo,
            event_id=event_id,
            username="alice",
            session_file=f"retention/{event_id}.jsonl",
            occurred_at=now - timedelta(days=days_old),
        )


def test_delete_older_than_limit_takes_the_oldest_expired_rows_first(usage_repo):
    """``limit`` bounds one prune call and the OLDEST expired rows go first, so a later call carries on where this
    one stopped. Breaks if the cap is ignored, takes an arbitrary subset (a newer expired row leaving before an
    older one) or reaches an unexpired row."""
    repo, _, _ = usage_repo
    # Inserted in scrambled age order, so only an explicit ORDER BY takes the two OLDEST.
    _seed_aged_events(repo, ("d38", 38), ("d40", 40), ("d5", 5), ("d37", 37), ("d39", 39))

    assert repo.delete_older_than(30, limit=2) == 2
    assert _event_ids(repo) == {"d38", "d37", "d5"}
    assert repo.delete_older_than(30, limit=2) == 2
    assert _event_ids(repo) == {"d5"}
    assert repo.delete_older_than(30, limit=2) == 0
    assert _event_ids(repo) == {"d5"}


def test_delete_older_than_limit_above_the_backlog_deletes_all_of_it(usage_repo):
    """A limit larger than the expired backlog is not a cap: every expired row goes and the count is exact."""
    repo, _, _ = usage_repo
    _seed_aged_events(repo, ("d40", 40), ("d39", 39), ("d5", 5))

    assert repo.delete_older_than(30, limit=1000) == 2
    assert _event_ids(repo) == {"d5"}


def test_delete_older_than_limit_breaks_timestamp_ties_by_id(usage_repo):
    """Rows with the same timestamp go in ``id`` order, bytewise on both backends, so the same rows are taken
    whichever backend runs the prune. Breaks if a backend falls back to its locale collation ("a1" before "B2")."""
    repo, _, _ = usage_repo
    at = datetime.now(UTC) - timedelta(days=40)
    for event_id in ("a1", "B2", "c3"):
        _seed_event(
            repo, event_id=event_id, username="alice", session_file=f"retention/{event_id}.jsonl", occurred_at=at
        )

    assert repo.delete_older_than(30, limit=1) == 1
    assert _event_ids(repo) == {"a1", "c3"}  # "B2" sorts first bytewise; a locale collation would take "a1"


@pytest.mark.parametrize("bad_limit", [0, -1])
def test_delete_older_than_rejects_a_limit_below_one(usage_repo, bad_limit):
    """``limit=0`` would silently make a prune do nothing forever, so it is an error, on both backends."""
    repo, _, _ = usage_repo
    with pytest.raises(ValueError):
        repo.delete_older_than(30, limit=bad_limit)


# ---------------------------------------------------------------------------
# rebuild_rollups (#728 — dual-backend marketplace usage rollup producer)
# ---------------------------------------------------------------------------


def _insert(repo, conn, backend, table, cols, rows):
    """Backend-aware raw INSERT — mirrors test_reports_contract.py's ``_insert``.

    Used to seed the marketplace_plugins / store_entities lookup tables and
    full-shape usage_events rows (skill_name / subagent_type / command_name)
    that the plain ``_seed_event`` helper above doesn't carry.
    """
    collist = ", ".join(cols)
    if backend == "duckdb":
        ph = ", ".join(["?"] * len(cols))
        sql = f"INSERT INTO {table} ({collist}) VALUES ({ph})"
        for r in rows:
            conn.execute(sql, [r[c] for c in cols])
    else:
        ph = ", ".join(f":{c}" for c in cols)
        sql = f"INSERT INTO {table} ({collist}) VALUES ({ph})"
        with repo._engine.begin() as c:
            for r in rows:
                c.execute(sa.text(sql), {k: r[k] for k in cols})


def _seed_curated_plugin(repo, conn, backend, plugin_name, marketplace_id="mp"):
    _insert(
        repo,
        conn,
        backend,
        "marketplace_registry",
        ["id", "name", "url"],
        [{"id": marketplace_id, "name": marketplace_id.upper(), "url": "https://example.test/repo.git"}],
    )
    _insert(
        repo,
        conn,
        backend,
        "marketplace_plugins",
        ["marketplace_id", "name"],
        [{"marketplace_id": marketplace_id, "name": plugin_name}],
    )


def _seed_full_event(
    repo,
    conn,
    backend,
    *,
    event_id,
    occurred_at,
    skill_name=None,
    subagent_type=None,
    command_name=None,
    event_type="tool_use",
    tool_name=None,
    username="alice",
    user_id="uid-alice",
    session_id="s1",
    session_file="s1.jsonl",
):
    cols = [
        "id",
        "session_id",
        "session_file",
        "username",
        "user_id",
        "event_type",
        "tool_name",
        "skill_name",
        "subagent_type",
        "command_name",
        "is_error",
        "source",
        "occurred_at",
        "processor_version",
    ]
    _insert(
        repo,
        conn,
        backend,
        "usage_events",
        cols,
        [
            {
                "id": event_id,
                "session_id": session_id,
                "session_file": session_file,
                "username": username,
                "user_id": user_id,
                "event_type": event_type,
                "tool_name": tool_name,
                "skill_name": skill_name,
                "subagent_type": subagent_type,
                "command_name": command_name,
                "is_error": False,
                "source": "builtin",
                "occurred_at": occurred_at,
                "processor_version": 5,
            }
        ],
    )


def test_rebuild_rollups_daily_fact_identical_across_backends(usage_repo):
    """Same seed -> identical usage_marketplace_item_daily row on both engines."""
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    for i in range(3):
        _seed_full_event(
            repo,
            conn,
            backend,
            event_id=f"ep-{i}",
            occurred_at=today,
            tool_name="Skill",
            skill_name="myplug:design",
        )

    repo.rebuild_rollups(since_day=today.date())

    if backend == "duckdb":
        rows = conn.execute(
            "SELECT source, type, parent_plugin, name, count FROM usage_marketplace_item_daily "
            "WHERE type='skill' ORDER BY name"
        ).fetchall()
    else:
        with repo._engine.connect() as c:
            rows = c.execute(
                sa.text(
                    "SELECT source, type, parent_plugin, name, count FROM usage_marketplace_item_daily "
                    "WHERE type='skill' ORDER BY name"
                )
            ).fetchall()
    assert [tuple(r) for r in rows] == [("curated", "skill", "myplug", "design", 3)]


def test_rebuild_rollups_stale_entity_removed_identically_across_backends(usage_repo):
    """Devin Review finding on PR #909 (BUG_...0001 / BUG_...0002): the ON
    CONFLICT DO UPDATE rewrite on the DuckDB side must still remove a
    marketplace item's daily-fact and sliding-window rows once its source
    event is gone (entity unapproved, event corrected/deleted) — the same
    behavior the Postgres sibling gets for free from its DELETE-then-INSERT.
    Seeds two distinct curated plugins (not a builtin tool — see
    test_builtin_excluded in test_usage_rollups.py — which never enters
    these tables at all and would make the "stale" side a no-op), rebuilds,
    purges one plugin's only event, rebuilds again, and asserts the stale
    plugin's rows are gone from BOTH tables on BOTH backends (not just that
    the crash doesn't recur — see test_usage_rollups.py for that guarantee
    on the DuckDB side alone)."""
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    _seed_curated_plugin(repo, conn, backend, "otherplug", marketplace_id="mp2")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="ep-keep",
        occurred_at=today,
        tool_name="Skill",
        skill_name="myplug:design",
        session_file="keep.jsonl",
    )
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="ep-stale",
        occurred_at=today,
        tool_name="Skill",
        skill_name="otherplug:gone",
        session_file="stale.jsonl",
    )
    repo.rebuild_rollups(since_day=today.date())

    def _names(table, extra_where=""):
        sql = f"SELECT name FROM {table} WHERE 1=1 {extra_where}"
        if backend == "duckdb":
            return {r[0] for r in conn.execute(sql).fetchall()}
        with repo._engine.connect() as c:
            return {r[0] for r in c.execute(sa.text(sql)).fetchall()}

    assert _names("usage_marketplace_item_daily") == {"design", "myplug", "gone", "otherplug"}
    assert _names("usage_marketplace_item_window", "AND period_label='last_7d'") == {
        "design",
        "myplug",
        "gone",
        "otherplug",
    }

    repo.purge_for_session("stale.jsonl")
    repo.rebuild_rollups(since_day=today.date())

    daily_names = _names("usage_marketplace_item_daily")
    window_names = _names("usage_marketplace_item_window", "AND period_label='last_7d'")
    assert daily_names == {"design", "myplug"}, f"stale entity must be gone from daily fact table, got {daily_names}"
    assert window_names == {"design", "myplug"}, f"stale entity must be gone from window table, got {window_names}"


def test_rebuild_rollups_since_day_none_is_full_rebuild(usage_repo):
    """since_day=None must cover ALL history, not just the last 7 days — the
    #728 semantics fix (docstring already promised this; code defaulted to
    today-7). Seeds a 20-day-old event and asserts it lands in the daily
    fact table when since_day is omitted."""
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    old_day = datetime.now(UTC) - timedelta(days=20)
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="old-1",
        occurred_at=old_day,
        tool_name="Skill",
        skill_name="myplug:design",
    )

    repo.rebuild_rollups()  # since_day=None -> full rebuild

    if backend == "duckdb":
        n = conn.execute(
            "SELECT COUNT(*) FROM usage_marketplace_item_daily WHERE type='skill' AND name='design'"
        ).fetchone()[0]
    else:
        with repo._engine.connect() as c:
            n = c.execute(
                sa.text("SELECT COUNT(*) FROM usage_marketplace_item_daily WHERE type='skill' AND name='design'")
            ).scalar()
    assert n == 1


def test_rebuild_rollups_explicit_cutoff_is_incremental(usage_repo):
    """An explicit since_day only rebuilds days >= cutoff — the steady-state
    scheduler-tick behaviour. A 20-day-old event must NOT appear when the
    cutoff is 'today'."""
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    old_day = today - timedelta(days=20)
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="old-2",
        occurred_at=old_day,
        tool_name="Skill",
        skill_name="myplug:design",
    )

    repo.rebuild_rollups(since_day=today.date())

    if backend == "duckdb":
        n = conn.execute("SELECT COUNT(*) FROM usage_marketplace_item_daily").fetchone()[0]
    else:
        with repo._engine.connect() as c:
            n = c.execute(sa.text("SELECT COUNT(*) FROM usage_marketplace_item_daily")).scalar()
    assert n == 0


def test_rebuild_rollups_force_30d_populates_window(usage_repo):
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="e1",
        occurred_at=today,
        tool_name="Skill",
        skill_name="myplug:design",
    )

    repo.rebuild_rollups(since_day=today.date(), force_30d=True)

    if backend == "duckdb":
        n = conn.execute("SELECT COUNT(*) FROM usage_marketplace_item_window WHERE period_label='last_30d'").fetchone()[
            0
        ]
    else:
        with repo._engine.connect() as c:
            n = c.execute(
                sa.text("SELECT COUNT(*) FROM usage_marketplace_item_window WHERE period_label='last_30d'")
            ).scalar()
    assert n >= 1


def _tracker_ts(repo, conn, backend):
    sql = "SELECT processed_at FROM session_processor_state WHERE processor_name='marketplace_rollup_30d'"
    if backend == "duckdb":
        row = conn.execute(sql).fetchone()
        return row[0] if row else None
    with repo._engine.connect() as c:
        return c.execute(sa.text(sql)).scalar()


def test_rebuild_rollups_30d_throttled_until_force(usage_repo):
    """The hourly 30d-window throttle behaves identically on both backends:
    a second rebuild within the window leaves the tracker untouched;
    force_30d=True advances it."""
    repo, conn, backend = usage_repo
    _seed_curated_plugin(repo, conn, backend, "myplug")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="thr-1",
        occurred_at=today,
        tool_name="Skill",
        skill_name="myplug:design",
    )

    repo.rebuild_rollups(since_day=today.date())
    t1 = _tracker_ts(repo, conn, backend)
    assert t1 is not None

    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="thr-2",
        occurred_at=today,
        tool_name="Skill",
        skill_name="myplug:design",
    )
    repo.rebuild_rollups(since_day=today.date())
    assert _tracker_ts(repo, conn, backend) == t1, "tracker must not advance within the throttle window"

    repo.rebuild_rollups(since_day=today.date(), force_30d=True)
    assert _tracker_ts(repo, conn, backend) > t1


def _query(repo, conn, backend, sql):
    if backend == "duckdb":
        return [tuple(r) for r in conn.execute(sql).fetchall()]
    with repo._engine.connect() as c:
        return [tuple(r) for r in c.execute(sa.text(sql)).fetchall()]


def test_rebuild_rollups_attributes_bare_skill_names_and_heals_history_once(usage_repo, tmp_path, monkeypatch):
    repo, conn, backend = usage_repo
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    skill_md = tmp_path / "marketplaces" / "mp" / "plugins" / "wallet" / "skills" / "agent-wallet" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("---\nname: agent-wallet\n---\nbody\n", encoding="utf-8")
    _seed_curated_plugin(repo, conn, backend, "wallet")
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    old_day = today - timedelta(days=20)
    _seed_full_event(
        repo, conn, backend, event_id="bare-old", occurred_at=old_day, tool_name="Skill", skill_name="agent-wallet"
    )
    _seed_full_event(
        repo,
        conn,
        backend,
        event_id="bare-new",
        occurred_at=today,
        tool_name="Skill",
        skill_name="agent-wallet",
        user_id="uid-bob",
    )

    repo.rebuild_rollups(since_day=today.date(), upgrade_attribution=True)

    plugin_daily = (
        "SELECT count FROM usage_marketplace_item_daily WHERE type = 'plugin' AND name = 'wallet' ORDER BY day"
    )
    assert _query(repo, conn, backend, plugin_daily) == [(1,), (1,)]
    assert _query(
        repo,
        conn,
        backend,
        "SELECT invocations, distinct_users FROM usage_marketplace_item_window "
        "WHERE period_label = 'last_30d' AND type = 'plugin' AND name = 'wallet'",
    ) == [(2, 2)]
    marker = (
        "SELECT items_extracted FROM session_processor_state "
        "WHERE processor_name = 'marketplace_attribution' AND session_file = '__rollup__'"
    )
    from services.session_processors.usage_lib import MARKETPLACE_ATTRIBUTION_VERSION

    assert _query(repo, conn, backend, marker) == [(MARKETPLACE_ATTRIBUTION_VERSION,)]

    _seed_full_event(
        repo, conn, backend, event_id="bare-old-2", occurred_at=old_day, tool_name="Skill", skill_name="agent-wallet"
    )
    repo.rebuild_rollups(since_day=today.date(), upgrade_attribution=True)

    assert _query(repo, conn, backend, plugin_daily) == [(1,), (1,)]


def test_rebuild_rollups_does_not_stamp_history_marker_from_a_partial_index(usage_repo, tmp_path, monkeypatch):
    repo, conn, backend = usage_repo
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    skill_md = tmp_path / "marketplaces" / "mp" / "plugins" / "wallet" / "skills" / "agent-wallet" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("---\nname: agent-wallet\n---\nbody\n", encoding="utf-8")
    _seed_curated_plugin(repo, conn, backend, "wallet")
    _insert(
        repo,
        conn,
        backend,
        "marketplace_plugins",
        ["marketplace_id", "name"],
        [{"marketplace_id": "mp", "name": "not-cloned"}],
    )
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)
    _seed_full_event(
        repo, conn, backend, event_id="partial-1", occurred_at=today, tool_name="Skill", skill_name="agent-wallet"
    )

    repo.rebuild_rollups(since_day=today.date(), upgrade_attribution=True)

    marker = (
        "SELECT items_extracted FROM session_processor_state "
        "WHERE processor_name = 'marketplace_attribution' AND session_file = '__rollup__'"
    )
    assert _query(repo, conn, backend, marker) == []
    assert _query(
        repo,
        conn,
        backend,
        "SELECT SUM(count) FROM usage_marketplace_item_daily WHERE type = 'plugin' AND name = 'wallet'",
    ) == [(None,)]


def test_rebuild_rollups_without_upgrade_flag_leaves_the_marker_unset(usage_repo, tmp_path, monkeypatch):
    repo, conn, backend = usage_repo
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    today = datetime.now(UTC).replace(hour=10, minute=0, second=0, microsecond=0)

    repo.rebuild_rollups(since_day=today.date(), upgrade_attribution=False)

    marker = (
        "SELECT items_extracted FROM session_processor_state "
        "WHERE processor_name = 'marketplace_attribution' AND session_file = '__rollup__'"
    )
    assert _query(repo, conn, backend, marker) == []


def _session_event(event_id: str, session_file: str, *, source: str = "builtin", ref_id: str | None = None) -> dict:
    return {
        "id": event_id,
        "session_id": "s",
        "session_file": session_file,
        "username": "alice",
        "event_type": "slash_command",
        "command_name": "wallet",
        "is_error": False,
        "source": source,
        "ref_id": ref_id,
        "occurred_at": datetime(2026, 6, 1, tzinfo=UTC),
        "user_id": "uid-alice",
    }


def test_replace_session_events_makes_the_session_equal_the_new_parse(usage_repo):
    repo, conn, backend = usage_repo
    repo.upsert_events(
        [
            _session_event("kept", "u/chat-1.jsonl"),
            _session_event("dropped", "u/chat-1.jsonl"),
            _session_event("unchanged", "u/chat-1.jsonl"),
            _session_event("other-session", "u/chat-2.jsonl"),
        ],
        processor_version=14,
    )

    written = repo.replace_session_events(
        "u/chat-1.jsonl",
        [
            _session_event("kept", "u/chat-1.jsonl", source="curated", ref_id="wallet"),
            _session_event("unchanged", "u/chat-1.jsonl"),
            _session_event("added", "u/chat-1.jsonl"),
        ],
        processor_version=14,
    )

    assert written == 3
    assert _event_ids(repo) == {"kept", "unchanged", "added", "other-session"}
    assert _query(repo, conn, backend, "SELECT source, ref_id FROM usage_events WHERE id = 'kept'") == [
        ("curated", "wallet")
    ]


def test_replace_session_events_with_no_rows_clears_only_that_session(usage_repo):
    repo, _, _ = usage_repo
    repo.upsert_events(
        [_session_event("a", "u/chat-1.jsonl"), _session_event("b", "u/chat-2.jsonl")],
        processor_version=13,
    )

    assert repo.replace_session_events("u/chat-1.jsonl", [], processor_version=14) == 0

    assert _event_ids(repo) == {"b"}


def test_replace_session_events_restamps_rows_from_an_older_processor_version(usage_repo):
    repo, conn, backend = usage_repo
    repo.upsert_events([_session_event("a", "u/chat-1.jsonl")], processor_version=13)

    repo.replace_session_events("u/chat-1.jsonl", [_session_event("a", "u/chat-1.jsonl")], processor_version=14)

    assert _query(repo, conn, backend, "SELECT processor_version FROM usage_events WHERE id = 'a'") == [(14,)]


def test_replace_session_events_refreshes_is_error_on_a_retained_event(usage_repo):
    repo, conn, backend = usage_repo
    repo.upsert_events([_session_event("a", "u/chat-1.jsonl")], processor_version=14)
    failed = {**_session_event("a", "u/chat-1.jsonl"), "is_error": True}

    repo.replace_session_events("u/chat-1.jsonl", [failed], processor_version=14)

    assert _query(repo, conn, backend, "SELECT is_error FROM usage_events WHERE id = 'a'") == [(True,)]


# ---------------------------------------------------------------------------
# home_stats — /home status frame counter (cross-engine contract)
# ---------------------------------------------------------------------------


def test_home_stats_identical_across_backends(usage_repo):
    """home_stats must return the same sessions/prompts/tokens/projects
    dict on DuckDB and Postgres."""
    repo, _, _ = usage_repo
    since = datetime(2026, 1, 1, tzinfo=UTC)
    after = datetime(2026, 6, 1, tzinfo=UTC)
    before = datetime(2025, 12, 1, tzinfo=UTC)  # outside window

    _seed_summary(
        repo,
        session_file="alice/s1.jsonl",
        username="alice",
        user_id="uid-alice",
        started_at=after,
        user_messages=3,
        input_tokens=100,
        output_tokens=50,
        cache_read_tokens=20,
        cache_creation_tokens=10,
    )
    _seed_summary(
        repo,
        session_file="alice/s2.jsonl",
        username="alice",
        user_id="uid-alice",
        started_at=after,
        user_messages=7,
        input_tokens=200,
        output_tokens=80,
    )
    # Row outside the window — must NOT count.
    _seed_summary(
        repo,
        session_file="alice/s_old.jsonl",
        username="alice",
        user_id="uid-alice",
        started_at=before,
        user_messages=99,
        input_tokens=9999,
        output_tokens=9999,
    )
    # Row for a different user — must NOT count.
    _seed_summary(
        repo,
        session_file="bob/s1.jsonl",
        username="bob",
        user_id="uid-bob",
        started_at=after,
        user_messages=5,
        input_tokens=500,
    )

    # Two distinct cwd values → projects = 2.
    repo.upsert_events(
        [
            {
                "id": "ev-1",
                "session_id": "s1",
                "session_file": "alice/s1.jsonl",
                "username": "alice",
                "user_id": "uid-alice",
                "event_type": "tool",
                "tool_name": "Read",
                "is_error": False,
                "source": "curated",
                "occurred_at": after,
                "cwd": "/projects/alpha",
            },
            {
                "id": "ev-2",
                "session_id": "s2",
                "session_file": "alice/s2.jsonl",
                "username": "alice",
                "user_id": "uid-alice",
                "event_type": "tool",
                "tool_name": "Read",
                "is_error": False,
                "source": "curated",
                "occurred_at": after,
                "cwd": "/projects/beta",
            },
            {
                "id": "ev-4",
                "session_id": "s2",
                "session_file": "alice/s2.jsonl",
                "username": "alice",
                "user_id": "uid-alice",
                "event_type": "tool",
                "tool_name": "Read",
                "is_error": False,
                "source": "curated",
                "occurred_at": after,
                "cwd": "/projects/beta/",
            },
            # Event with cwd=None must NOT count toward projects.
            {
                "id": "ev-3",
                "session_id": "s1",
                "session_file": "alice/s1.jsonl",
                "username": "alice",
                "user_id": "uid-alice",
                "event_type": "tool",
                "tool_name": "Write",
                "is_error": False,
                "source": "curated",
                "occurred_at": after,
                "cwd": None,
            },
        ],
        processor_version=1,
    )

    result = repo.home_stats(user_id="uid-alice", username="alice", since=since)

    assert result["sessions"] == 2
    assert result["prompts"] == 10  # 3 + 7
    assert result["input_tokens"] == 300  # 100 + 200
    assert result["output_tokens"] == 130  # 50 + 80
    assert result["cache_read"] == 20
    assert result["cache_creation"] == 10
    assert result["projects"] == 2
    assert result["projects_covered"] == 2


# ---------------------------------------------------------------------------
# admin telemetry export + text-to-SQL execution
# (backend-routing fix: /api/admin/telemetry/{export,ask} read through the
# factory instead of the always-DuckDB request connection)
# ---------------------------------------------------------------------------


def test_export_events_and_count_identical_across_backends(usage_repo):
    repo, _, _ = usage_repo
    base = datetime(2026, 5, 10, 10, 0, tzinfo=UTC)
    for i in range(3):
        _seed_event(
            repo,
            event_id=f"exp-{i}",
            username="alice" if i < 2 else "bob",
            session_file="alice/a.jsonl",
            occurred_at=base + timedelta(days=i),
        )

    # unfiltered: full width, all rows, ascending occurred_at
    cols, rows = repo.export_events({})
    assert "id" in cols and "occurred_at" in cols and "username" in cols
    assert len(rows) == 3
    ids = [r[cols.index("id")] for r in rows]
    assert ids == ["exp-0", "exp-1", "exp-2"]
    assert repo.count_events_export({}) == 3

    # since / until half-open window
    assert repo.count_events_export({"since": base + timedelta(days=1)}) == 2
    window = {"since": base, "until": base + timedelta(days=1)}
    _, w_rows = repo.export_events(window)
    assert len(w_rows) == 1
    assert repo.count_events_export(window) == 1

    # username + source filters
    assert repo.count_events_export({"username": "bob"}) == 1
    assert repo.count_events_export({"source": "curated"}) == 3
    assert repo.count_events_export({"source": "builtin"}) == 0


def test_execute_readonly_select_identical_across_backends(usage_repo):
    repo, _, _ = usage_repo
    base = datetime(2026, 5, 10, 10, 0, tzinfo=UTC)
    for i in range(2):
        _seed_event(
            repo,
            event_id=f"sel-{i}",
            username="alice",
            session_file="alice/a.jsonl",
            occurred_at=base + timedelta(hours=i),
        )

    cols, rows = repo.execute_readonly_select(
        "SELECT username, COUNT(*) AS n FROM usage_events WHERE username LIKE 'ali%' GROUP BY username ORDER BY username",
        max_rows=10,
        timeout_ms=5000,
    )
    assert cols == ["username", "n"]
    assert [(r[0], int(r[1])) for r in rows] == [("alice", 2)]

    _, capped = repo.execute_readonly_select(
        "SELECT i FROM generate_series(1, 50) AS t(i)", max_rows=10, timeout_ms=5000
    )
    assert len(capped) == 10


_SLOW_SELECT = {
    "pg": "SELECT pg_sleep(5)",
    "duckdb": "SELECT SUM(a.range * b.range) FROM range(100000000) a, range(100000000) b",
}


def test_execute_readonly_select_discards_writes_and_times_out(usage_repo):
    repo, _, backend = usage_repo
    if backend == "pg":
        with pytest.raises(Exception, match="read-only transaction"):
            repo.execute_readonly_select("SELECT lo_from_bytea(0, 'x'::bytea)", max_rows=1, timeout_ms=5000)
    else:
        repo.execute_readonly_select("CREATE TABLE ask_write_probe AS SELECT 1 AS x", max_rows=1, timeout_ms=5000)
        with pytest.raises(Exception, match="ask_write_probe"):
            repo.execute_readonly_select("SELECT x FROM ask_write_probe", max_rows=1, timeout_ms=5000)

    with pytest.raises(TimeoutError):
        repo.execute_readonly_select(_SLOW_SELECT[backend], max_rows=1, timeout_ms=200)


# ---------------------------------------------------------------------------
# UTC day bucketing (PG-only) — day buckets must be UTC days regardless of the
# Postgres session TimeZone. DuckDB gets this from the pinned UTC session in
# src/duckdb_conn.py; on PG every day-grain CAST must pin AT TIME ZONE 'UTC'
# (see the reports_pg module docstring for the invariant).
# ---------------------------------------------------------------------------


@pytest.fixture
def pg_repo_skewed_tz(pg_engine_at_head, monkeypatch):
    """PG repo whose pooled connections run in a session TimeZone whose local
    date is guaranteed to differ from the UTC date right now."""
    repo, _ = _make_pg_repo(pg_engine_at_head, monkeypatch)
    # UTC hour >= 12 -> UTC+14 is already tomorrow; else UTC-12 is yesterday.
    # (POSIX Etc/GMT signs are inverted: Etc/GMT-14 == UTC+14.)
    tz = "Etc/GMT-14" if datetime.now(UTC).hour >= 12 else "Etc/GMT+12"

    def _set_tz(dbapi_conn, _record):
        cur = dbapi_conn.cursor()
        cur.execute(f"SET TIME ZONE '{tz}'")
        cur.close()
        # PG's SET is transactional — commit it, or the pool's
        # reset-on-return rollback reverts the GUC on check-in.
        dbapi_conn.commit()

    sa.event.listen(repo._engine, "connect", _set_tz)
    repo._engine.dispose()  # drop pre-listener pooled connections
    yield repo
    sa.event.remove(repo._engine, "connect", _set_tz)
    repo._engine.dispose()


def test_pg_day_bucketing_is_utc_regardless_of_session_timezone(pg_repo_skewed_tz):
    repo = pg_repo_skewed_tz
    utc_now = datetime.now(UTC)
    utc_day = utc_now.date()

    # Sanity: the session clock really is on the other side of midnight.
    with repo._engine.connect() as c:
        local_today = c.execute(sa.text("SELECT CURRENT_DATE")).scalar_one()
    assert local_today != utc_day

    _seed_curated_plugin(repo, None, "pg", "myplug")
    _seed_full_event(
        repo,
        None,
        "pg",
        event_id="tz-1",
        occurred_at=utc_now,
        tool_name="Skill",
        skill_name="myplug:design",
    )

    # Producer: the persisted daily fact must carry the UTC day label
    # (two rows: the skill leaf + the plugin-level rollup, same day).
    repo.rebuild_rollups(since_day=utc_day - timedelta(days=1))
    with repo._engine.connect() as c:
        days = [r[0] for r in c.execute(sa.text("SELECT day FROM usage_marketplace_item_daily")).fetchall()]
    assert days and set(days) == {utc_day}

    # Read path: day-grain aggregates bucket on UTC days too.
    dau = repo.summary_dau(utc_day - timedelta(days=1))
    assert dau.get(utc_day) == 1

    # started_at path (usage_session_summary): same UTC pin.
    _seed_summary(
        repo,
        session_file="alice/tz.jsonl",
        username="alice@example.com",
        user_id="uid-alice",
        started_at=utc_now,
        input_tokens=7,
    )
    tokens = repo.tokens_daily_series("uid-alice", days=3)
    assert [r["day"] for r in tokens] == [utc_day.isoformat()]

    # audit_log.timestamp path (query-telemetry frequency): same UTC pin.
    with repo._engine.begin() as c:
        c.execute(
            sa.text(
                "INSERT INTO audit_log (id, timestamp, user_id, action, resource) "
                "VALUES ('tz-a1', :ts, 'uid', 'query.remote', 'table:foo')"
            ),
            {"ts": utc_now},
        )
    telemetry = repo.summary_query_telemetry(cutoff=utc_now - timedelta(days=1))
    assert [f["day"] for f in telemetry["frequency"]] == [utc_day.isoformat()]


def test_upsert_summary_uploaded_at_first_arrival_wins(usage_repo):
    """PR-C contract: uploaded_at stamps at first ingest; re-processing the
    same session keeps the original arrival stamp (both backends)."""
    from datetime import datetime

    repo, _, _ = usage_repo
    base = {
        "session_file": "u-9/arr.jsonl",
        "session_id": "arr",
        "username": "arr@example.com",
        "user_id": "u-9",
        "started_at": datetime.now(UTC),
    }
    repo.upsert_summary(dict(base), processor_version=1)
    rows = repo.sessions_list(
        {"since": datetime(2000, 1, 1, tzinfo=UTC), "anchor": "uploaded"},
        sort_col="uploaded_at",
        direction="desc",
        limit=10,
        offset=0,
    )
    first = next(r for r in rows if r["session_id"] == "arr")["uploaded_at"]
    assert first is not None
    repo.upsert_summary(dict(base), processor_version=2)
    rows = repo.sessions_list(
        {"since": datetime(2000, 1, 1, tzinfo=UTC), "anchor": "uploaded"},
        sort_col="uploaded_at",
        direction="desc",
        limit=10,
        offset=0,
    )
    second = next(r for r in rows if r["session_id"] == "arr")["uploaded_at"]
    assert second == first


def test_session_file_basenames_since_windows_on_arrival(usage_repo):
    """PR-C: the reconciliation target — basenames of ingested summaries,
    windowed on COALESCE(uploaded_at, started_at). Both backends."""
    from datetime import datetime, timedelta

    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    for sid, uploaded in (("new1", now), ("new2", now)):
        repo.upsert_summary(
            {
                "session_file": f"u-7/{sid}.jsonl",
                "session_id": sid,
                "username": "rec@example.com",
                "user_id": "u-7",
                "started_at": now - timedelta(days=90),
                "uploaded_at": uploaded,
            },
            processor_version=1,
        )
    repo.upsert_summary(
        {
            "session_file": "u-7/old.jsonl",
            "session_id": "old",
            "username": "rec@example.com",
            "user_id": "u-7",
            "started_at": now - timedelta(days=90),
            "uploaded_at": now - timedelta(days=90),
        },
        processor_version=1,
    )
    got = repo.session_file_basenames_since(now - timedelta(days=1))
    assert got == {"new1.jsonl", "new2.jsonl"}


# ---------------------------------------------------------------------------
# query telemetry: registered-table join + success/failure split
# ---------------------------------------------------------------------------


def _seed_query_audit(repo, backend, conn, rows):
    """Insert raw audit_log query rows through whichever engine is under test."""
    stmt = (
        "INSERT INTO audit_log (id, timestamp, user_id, action, resource, result) "
        "VALUES (:id, :ts, 'uid', :action, :resource, :result)"
    )
    if backend == "duckdb":
        for r in rows:
            conn.execute(
                stmt.replace(":id", "?")
                .replace(":ts", "?")
                .replace(":action", "?")
                .replace(":resource", "?")
                .replace(":result", "?"),
                [r["id"], r["ts"], r["action"], r["resource"], r["result"]],
            )
    else:
        with repo._engine.begin() as c:
            for r in rows:
                c.execute(sa.text(stmt), r)


def _seed_registered_table(
    repo,
    backend,
    conn,
    table_id,
    *,
    name=None,
    bucket=None,
    source_table=None,
    bq_fqn=None,
):
    """Register one BigQuery row. `bucket`/`source_table`/`bq_fqn` are the
    columns that make a `bq."<dataset>"."<table>"` path resolvable back to
    this id — the registry gate accepts direct references on exactly that
    (bucket, source_table) pair."""
    params = {
        "id": table_id,
        "name": name or table_id,
        "bucket": bucket,
        "source_table": source_table,
        "bq_fqn": bq_fqn,
    }
    stmt = (
        "INSERT INTO table_registry "
        "(id, name, source_type, query_mode, bucket, source_table, bq_fqn) "
        "VALUES (:id, :name, 'bigquery', 'remote', :bucket, :source_table, :bq_fqn)"
    )
    if backend == "duckdb":
        conn.execute(
            stmt.replace(":id", "?")
            .replace(":name", "?")
            .replace(":bucket", "?")
            .replace(":source_table", "?")
            .replace(":bq_fqn", "?"),
            [
                params["id"],
                params["name"],
                params["bucket"],
                params["source_table"],
                params["bq_fqn"],
            ],
        )
    else:
        with repo._engine.begin() as c:
            c.execute(sa.text(stmt), params)


def test_query_telemetry_flags_unregistered_table_names(usage_repo):
    """A parsed name absent from table_registry must be marked, not silently
    presented as a real table. Both backends."""
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    _seed_registered_table(repo, backend, conn, "orders")
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            {"id": "q1", "ts": now, "action": "query.remote", "resource": "table:orders", "result": "success"},
            {"id": "q2", "ts": now, "action": "query.remote", "resource": "table:not_a_table", "result": "success"},
        ],
    )

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert by_id["orders"]["registered"] is True
    assert by_id["not_a_table"]["registered"] is False


def test_query_telemetry_counts_failures_per_table(usage_repo):
    """`failed` must be reported alongside `queries` so a name that never
    succeeded is distinguishable from real usage. Both backends."""
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            {"id": "f1", "ts": now, "action": "query.local", "resource": "table:ghost", "result": "error.400"},
            {"id": "f2", "ts": now, "action": "query.local", "resource": "table:ghost", "result": "error.400"},
            {"id": "s1", "ts": now, "action": "query.local", "resource": "table:real_one", "result": "success"},
        ],
    )

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert by_id["ghost"]["queries"] == 2
    assert by_id["ghost"]["failed"] == 2
    assert by_id["real_one"]["queries"] == 1
    assert by_id["real_one"]["failed"] == 0


def test_query_telemetry_ranks_by_successful_queries(usage_repo):
    """A name that failed every time must not outrank a table with genuine
    usage, even when its raw attempt count is higher. Both backends.

    The motivating shape: a scheduled job retrying a deleted local snapshot
    every few minutes put a table that does not exist at the top of the
    ranking, above every table anyone actually queried.
    """
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    rows = [
        {"id": f"g{i}", "ts": now, "action": "query.local", "resource": "table:ghost", "result": "error.400"}
        for i in range(3)
    ]
    rows.append({"id": "r1", "ts": now, "action": "query.local", "resource": "table:real_one", "result": "success"})
    _seed_query_audit(repo, backend, conn, rows)

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    ranked = [r["table_id"] for r in out["top_tables"]]

    assert ranked.index("real_one") < ranked.index("ghost")


# ---------------------------------------------------------------------------
# query telemetry: fully-qualified path identity
#
# The recorded resource is the whole path the SQL named. The aggregation folds
# a path onto the registry id that owns it and leaves any other path verbatim,
# so physically different tables that share a name stay apart and a gated path
# is not reported as unregistered (Devin Review on #1121, thread
# "Fully-qualified paths collapse to the bare table name").
# ---------------------------------------------------------------------------


def test_query_telemetry_keeps_same_named_tables_in_different_projects_distinct(usage_repo):
    """`proj_a.ds1.orders` and `proj_b.ds2.orders` are different tables. They
    must not share a row, and neither may inherit `registered` from an
    unrelated registry id that happens to be `orders`. Both backends."""
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    _seed_registered_table(repo, backend, conn, "orders")
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            {
                "id": "a1",
                "ts": now,
                "action": "query.remote",
                "resource": "table:proj_a.ds1.orders",
                "result": "success",
            },
            {
                "id": "a2",
                "ts": now,
                "action": "query.remote",
                "resource": "table:proj_a.ds1.orders",
                "result": "success",
            },
            {
                "id": "b1",
                "ts": now,
                "action": "query.remote",
                "resource": "table:proj_b.ds2.orders",
                "result": "success",
            },
        ],
    )

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert by_id["proj_a.ds1.orders"]["queries"] == 2
    assert by_id["proj_b.ds2.orders"]["queries"] == 1
    assert by_id["proj_a.ds1.orders"]["registered"] is False
    assert by_id["proj_b.ds2.orders"]["registered"] is False
    # The registry row itself saw no traffic, so it is not in the ranking.
    assert "orders" not in by_id


def test_query_telemetry_marks_a_registry_gated_bq_path_registered(usage_repo):
    """A direct `bq."dataset"."table"` reference only executes because the
    registry gate resolved it, so it must report as the registered table it
    reached — under the registry id, not the path. Both backends."""
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    _seed_registered_table(
        repo,
        backend,
        conn,
        "ledger",
        bucket="finance",
        source_table="gl_entries",
        bq_fqn="my-project-123.finance.gl_entries",
    )
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            # The ATTACH-catalog spelling…
            {
                "id": "p1",
                "ts": now,
                "action": "query.remote",
                "resource": "table:bq.finance.gl_entries",
                "result": "success",
            },
            # …the full backtick FQN…
            {
                "id": "p2",
                "ts": now,
                "action": "query.remote",
                "resource": "table:my-project-123.finance.gl_entries",
                "result": "success",
            },
            # …and the bare registered name, which is also what pre-0.77.30 rows
            # carry for this table.
            {"id": "p3", "ts": now, "action": "query.local", "resource": "table:ledger", "result": "success"},
        ],
    )

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert by_id["ledger"]["registered"] is True
    # All three spellings are one table: one row carrying the full volume.
    assert by_id["ledger"]["queries"] == 3
    assert by_id["ledger"]["remote"] == 2
    assert by_id["ledger"]["local"] == 1
    assert set(by_id) == {"ledger"}
    freq = [r for r in out["frequency"] if r["table_id"] == "ledger"]
    assert len(freq) == 1
    assert (freq[0]["remote"], freq[0]["local"]) == (2, 1)


def test_query_telemetry_resolves_the_full_path_of_a_row_without_bq_fqn(usage_repo, monkeypatch):
    """A BigQuery row with NULL `bq_fqn` (the legacy registration shape) is
    reachable by full backtick path only as
    `<configured data project>.<bucket>.<source_table>` — the gate resolves it
    via find_by_bq_path(dataset, table) and rejects any other project. That
    spelling is therefore gated and executable, and must fold onto the registry
    id rather than showing up as a second, unregistered row. Both backends.
    Devin Review on this PR."""
    from datetime import datetime, timedelta

    from connectors.bigquery.access import get_bq_access

    repo, conn, backend = usage_repo
    # get_bq_access is process-cached; clear it around the call so the env var
    # is what the resolver reads, and no cached sentinel leaks into other tests.
    monkeypatch.setenv("BIGQUERY_PROJECT", "my-project-123")
    get_bq_access.cache_clear()

    now = datetime.now(UTC)
    _seed_registered_table(
        repo,
        backend,
        conn,
        "ledger",
        bucket="finance",
        source_table="gl_entries",  # bq_fqn stays NULL
    )
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            {
                "id": "n1",
                "ts": now,
                "action": "query.remote",
                "resource": "table:my-project-123.finance.gl_entries",
                "result": "success",
            },
            {
                "id": "n2",
                "ts": now,
                "action": "query.remote",
                "resource": "table:bq.finance.gl_entries",
                "result": "success",
            },
        ],
    )

    try:
        out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    finally:
        get_bq_access.cache_clear()
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert set(by_id) == {"ledger"}
    assert by_id["ledger"]["registered"] is True
    assert by_id["ledger"]["queries"] == 2


def test_query_telemetry_still_flags_a_genuinely_unregistered_qualified_path(usage_repo):
    """Resolution must not become a rubber stamp: a path no registry row owns
    stays flagged, and stays spelled the way the query wrote it. Both
    backends."""
    from datetime import datetime, timedelta

    repo, conn, backend = usage_repo
    now = datetime.now(UTC)
    _seed_registered_table(
        repo,
        backend,
        conn,
        "ledger",
        bucket="finance",
        source_table="gl_entries",
    )
    _seed_query_audit(
        repo,
        backend,
        conn,
        [
            {
                "id": "u1",
                "ts": now,
                "action": "query.remote",
                "resource": "table:bq.finance.gl_entries",
                "result": "success",
            },
            {
                "id": "u2",
                "ts": now,
                "action": "query.remote",
                "resource": "table:other-project.finance.gl_entries",
                "result": "success",
            },
            {"id": "u3", "ts": now, "action": "query.local", "resource": "table:not_a_table", "result": "success"},
        ],
    )

    out = repo.summary_query_telemetry(cutoff=now - timedelta(days=1))
    by_id = {r["table_id"]: r for r in out["top_tables"]}

    assert by_id["ledger"]["registered"] is True
    assert by_id["other-project.finance.gl_entries"]["registered"] is False
    assert by_id["not_a_table"]["registered"] is False


def test_tokens_by_model_for_users_groups_both_backends_the_same(usage_repo):
    """The windowed by-model read added for the leaderboard's bulk pricing.

    Both engines spell this query themselves, and the numbers it returns are
    priced into a dollar figure an admin reads — so a split that groups
    differently on one backend shows a different bill on that instance. Drives
    both through one assertion: grouping, the user filter, the window, and the
    POPULATION — which for a pricing read includes `<synthetic>` rows, empty
    placeholders among them. `REAL_SESSION_PREDICATE` is the adoption reads'
    convention, not this one; see the comments on the seeded rows below.
    """
    repo, _, _ = usage_repo
    now = datetime.now(UTC)
    old = now - timedelta(days=90)

    # Two models for one user, one for another, one out of window, one for a
    # user we do not ask about, and one synthetic row that must never price.
    _seed_summary(
        repo,
        session_file="bm/a1.jsonl",
        username="a",
        user_id="u-a",
        started_at=now,
        primary_model="m1",
        input_tokens=10,
        output_tokens=1,
    )
    _seed_summary(
        repo,
        session_file="bm/a2.jsonl",
        username="a",
        user_id="u-a",
        started_at=now,
        primary_model="m1",
        input_tokens=5,
        output_tokens=0,
    )
    _seed_summary(
        repo,
        session_file="bm/a3.jsonl",
        username="a",
        user_id="u-a",
        started_at=now,
        primary_model="m2",
        input_tokens=7,
        output_tokens=2,
    )
    _seed_summary(
        repo,
        session_file="bm/b1.jsonl",
        username="b",
        user_id="u-b",
        started_at=now,
        primary_model="m1",
        input_tokens=100,
        output_tokens=0,
    )
    _seed_summary(
        repo,
        session_file="bm/a-old.jsonl",
        username="a",
        user_id="u-a",
        started_at=old,
        primary_model="m1",
        input_tokens=999,
        output_tokens=0,
    )
    _seed_summary(
        repo,
        session_file="bm/c1.jsonl",
        username="c",
        user_id="u-c",
        started_at=now,
        primary_model="m1",
        input_tokens=555,
        output_tokens=0,
    )
    # Two `<synthetic>` rows, and this read counts BOTH — which is the
    # population contract, not an oversight. It is a PRICING read, and none
    # of the four summary reads the per-user pricing path uses
    # (`tokens_totals`, `tokens_by_model`, `tokens_daily_series`,
    # `list_sessions_for_user_self`) applies `REAL_SESSION_PREDICATE`; the
    # predicate belongs to the ADOPTION reads, which count activity. An
    # earlier revision applied it here, and the leaderboard's cost column
    # then dropped a token-bearing placeholder that the drill-down's cost
    # still priced — the two surfaces disagreeing about one user's spend
    # (Devin Review on #2520). The cross-surface guard is
    # `tests/test_usage_surfaces_agree.py`.
    _seed_summary(
        repo,
        session_file="bm/syn.jsonl",
        username="a",
        user_id="u-a",
        started_at=now,
        primary_model="<synthetic>",
        input_tokens=777,
        output_tokens=0,
    )

    # The EMPTY placeholder specifically — synthetic AND no tool calls AND no
    # active time — the one shape `REAL_SESSION_PREDICATE` would have
    # dropped. Seeded with a distinctive count so the assertion below proves
    # which way this read goes on both backends rather than leaving it
    # untested.
    _seed_summary(
        repo,
        session_file="bm/syn-empty.jsonl",
        username="a",
        user_id="u-a",
        started_at=now,
        primary_model="<synthetic>",
        input_tokens=424242,
        output_tokens=0,
        active_seconds=0,
        wall_seconds=0,
    )

    rows = repo.tokens_by_model_for_users(now - timedelta(days=30), ["u-a", "u-b"])
    got = {(r["user_id"], r["model"]): (r["input"], r["output"]) for r in rows}

    assert got.get(("u-a", "m1")) == (15, 1), "two sessions on one model must fold into one row"
    assert got.get(("u-a", "m2")) == (7, 2), "a second model is its own row — prices differ per model"
    assert got.get(("u-b", "m1")) == (100, 0)
    assert ("u-c", "m1") not in got, "a user outside the requested ids must not appear"
    # Both synthetic rows, folded into the one `<synthetic>` group: the
    # working one (777) and the empty placeholder (424242). A pricing read
    # must see the same rows the per-user pricing path sees, or the
    # leaderboard and the drill-down report different money for this user.
    assert got.get(("u-a", "<synthetic>")) == (777 + 424242, 0), (
        "this is a PRICING read, so its population must match the per-user "
        "pricing path's — which applies no REAL_SESSION_PREDICATE. Dropping "
        "the empty placeholder here is what made the two surfaces disagree "
        "(Devin Review on #2520)."
    )
    assert 999 not in [i for i, _o in got.values()], "a session outside the window must not be counted"


def test_tokens_by_model_for_users_is_empty_for_no_ids(usage_repo):
    """An empty page must not turn into an unfiltered scan of the table."""
    repo, _, _ = usage_repo
    assert repo.tokens_by_model_for_users(datetime.now(UTC) - timedelta(days=30), []) == []


def test_list_server_events_reads_back_what_emit_wrote(usage_repo):
    repo, _raw, _backend = usage_repo
    since = datetime.now(UTC) - timedelta(minutes=1)
    repo.emit_server_event(
        event_type="chat.next_action.accept", user_id="u1", username="a@x", props={"turn_id": "t1", "edited": False}
    )
    repo.emit_server_event(
        event_type="chat.next_action.accept", user_id="u2", username="b@x", props={"turn_id": "t2", "edited": True}
    )
    repo.emit_server_event(event_type="chat.message", user_id="u1", username="a@x", props={"surface": "web"})
    rows = repo.list_server_events("chat.next_action.accept", since)
    assert [r["user_id"] for r in rows] == ["u1", "u2"]
    assert rows[0]["props"] == {"turn_id": "t1", "edited": False}
    assert rows[1]["props"]["edited"] is True
    assert rows[0]["username"] == "a@x"
    assert repo.list_server_events("chat.next_action.accept", datetime.now(UTC) + timedelta(days=1)) == []
    assert len(repo.list_server_events("chat.next_action.accept", since, limit=1)) == 1


def test_list_server_events_pages_with_a_keyset_cursor_and_emit_is_idempotent_by_id(usage_repo):
    repo, _raw, _backend = usage_repo
    since = datetime.now(UTC) - timedelta(minutes=1)
    ids = [
        repo.emit_server_event(event_type="chat.next_action.offer", user_id=f"u{i}", username="x", props={"n": i})
        for i in range(5)
    ]
    assert len(set(ids)) == 5
    page1 = repo.list_server_events("chat.next_action.offer", since, limit=2)
    assert [r["props"]["n"] for r in page1] == [0, 1]
    cursor = (page1[-1]["occurred_at"], page1[-1]["id"])
    page2 = repo.list_server_events("chat.next_action.offer", since, limit=2, after=cursor)
    assert [r["props"]["n"] for r in page2] == [2, 3]
    cursor = (page2[-1]["occurred_at"], page2[-1]["id"])
    page3 = repo.list_server_events("chat.next_action.offer", since, limit=2, after=cursor)
    assert [r["props"]["n"] for r in page3] == [4]
    # The same event identity emitted twice is ONE row.
    first = repo.emit_server_event(
        event_type="chat.next_action.offer", user_id="u9", username="x", props={"n": 9}, event_id="nao_fixed"
    )
    second = repo.emit_server_event(
        event_type="chat.next_action.offer", user_id="u9", username="x", props={"n": 9}, event_id="nao_fixed"
    )
    assert first == second == "nao_fixed"
    rows = repo.list_server_events("chat.next_action.offer", since, limit=100)
    assert [r["id"] for r in rows].count("nao_fixed") == 1


def test_get_server_event_reads_one_row_by_its_idempotent_id(usage_repo):
    repo, _raw, _backend = usage_repo
    repo.emit_server_event(
        event_type="chat.next_action.offer", user_id="u1", username="x", props={"item_id": "km_1"}, event_id="nao_one"
    )
    got = repo.get_server_event("nao_one")
    assert got is not None and got["id"] == "nao_one" and got["props"] == {"item_id": "km_1"} and got["user_id"] == "u1"
    assert repo.get_server_event("nao_missing") is None
    assert repo.get_server_event("") is None


# ---------------------------------------------------------------------------
# Stage 1 of #2649 — the surface filter, the token sort key, and the
# per-model token totals the cost KPI is priced from. Both engines answer
# these identically or the sessions page tells two different stories about
# the same window depending on which backend an instance runs.
# ---------------------------------------------------------------------------


def test_the_source_filter_splits_chat_exports_from_cli_sessions(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="u1/chat-abc.jsonl", username="a@x", started_at=now, session_id="abc")
    _seed_summary(repo, session_file="u1/9f3c-claude.jsonl", username="a@x", started_at=now)
    # The prefix is anchored at the BASENAME: a CLI session whose own id
    # contains "chat-" is not a chat export.
    _seed_summary(repo, session_file="u1/dead-chat-notes.jsonl", username="a@x", started_at=now)
    since = now - timedelta(days=1)

    def _files(source):
        rows = repo.sessions_list(
            {"since": since, "source": source},
            sort_col="started_at",
            direction="DESC",
            limit=50,
            offset=0,
        )
        return {r["session_file"] for r in rows}

    assert _files("chat") == {"u1/chat-abc.jsonl"}
    assert _files("cli") == {"u1/9f3c-claude.jsonl", "u1/dead-chat-notes.jsonl"}
    assert _files(None) == _files("chat") | _files("cli")
    # The counts and KPIs read through the same predicate.
    assert repo.sessions_count({"since": since, "source": "chat"}) == 1
    assert repo.sessions_kpis({"since": since, "source": "cli"})["sessions_total"] == 2


def test_sorting_by_total_tokens_sums_all_four_counters(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    # Big only in CACHE — a sort over input + output alone reverses these.
    _seed_summary(
        repo, session_file="t/big.jsonl", username="a@x", started_at=now, input_tokens=1, cache_read_tokens=99_000
    )
    _seed_summary(
        repo, session_file="t/small.jsonl", username="a@x", started_at=now, input_tokens=500, output_tokens=500
    )

    rows = repo.sessions_list(
        {"since": now - timedelta(days=1)},
        sort_col="total_tokens",
        direction="DESC",
        limit=10,
        offset=0,
    )
    files = [r["session_file"] for r in rows]
    assert files.index("t/big.jsonl") < files.index("t/small.jsonl")


def test_token_totals_come_back_grouped_by_model(usage_repo):
    """Grouped, never pooled: the caller prices each group on its own model,
    so the grouping IS the correctness of the cost figure."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="g/opus1.jsonl",
        username="a@x",
        started_at=now,
        primary_model="claude-opus-5",
        input_tokens=1_000,
        cache_read_tokens=10,
    )
    _seed_summary(
        repo,
        session_file="g/opus2.jsonl",
        username="a@x",
        started_at=now,
        primary_model="claude-opus-5",
        input_tokens=2_000,
        output_tokens=7,
    )
    _seed_summary(
        repo,
        session_file="g/haiku.jsonl",
        username="a@x",
        started_at=now,
        primary_model="claude-haiku-4-5",
        input_tokens=4_000,
    )
    groups = {g["model"]: g for g in repo.sessions_token_totals_by_model({"since": now - timedelta(days=1)})}
    assert set(groups) == {"claude-opus-5", "claude-haiku-4-5"}
    assert groups["claude-opus-5"]["input_tokens"] == 3_000
    assert groups["claude-opus-5"]["output_tokens"] == 7
    assert groups["claude-opus-5"]["cache_read_tokens"] == 10
    assert groups["claude-haiku-4-5"]["input_tokens"] == 4_000
    # The filters are the listing's own, so a narrowed window narrows the bill.
    narrowed = repo.sessions_token_totals_by_model({"since": now - timedelta(days=1), "model": "claude-haiku-4-5"})
    assert [g["model"] for g in narrowed] == ["claude-haiku-4-5"]


def test_facets_report_the_surfaces_with_counts(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="f/chat-one.jsonl", username="a@x", started_at=now, session_id="one")
    _seed_summary(repo, session_file="f/cli-one.jsonl", username="a@x", started_at=now)
    _seed_summary(repo, session_file="f/cli-two.jsonl", username="b@x", started_at=now)

    facets = repo.sessions_facets(now - timedelta(days=1))
    assert {s["value"]: s["count"] for s in facets["sources"]} == {"chat": 1, "cli": 2}


def test_token_totals_report_how_many_sessions_were_actually_measured(usage_repo):
    """A window of unprocessed summaries sums to a perfectly ordinary 0.0.
    The counts are what let the caller tell that from "spent nothing"."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="m/measured.jsonl",
        username="a@x",
        started_at=now,
        primary_model="claude-haiku-4-5",
        input_tokens=10,
    )
    _seed_summary(repo, session_file="m/blank1.jsonl", username="a@x", started_at=now, primary_model="claude-haiku-4-5")
    _seed_summary(repo, session_file="m/blank2.jsonl", username="a@x", started_at=now, primary_model="claude-haiku-4-5")

    (group,) = repo.sessions_token_totals_by_model({"since": now - timedelta(days=1)})
    assert group["sessions"] == 3
    assert group["measured_sessions"] == 1


def test_facets_window_on_the_same_anchor_as_the_listing(usage_repo):
    """A chat exported today from a month-old conversation is IN the default
    (arrival-anchored) listing, so its surface has to be offerable for that
    window — a facet on `started_at` alone would drop it."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    old = now - timedelta(days=30)
    repo.upsert_summary(
        {
            "session_file": "u-9/chat-late.jsonl",
            "session_id": "late",  # NOT `chat-late.jsonl`'s signature id…
            "username": "late@example.com",
            "started_at": old,
            "ended_at": old,
            "uploaded_at": now,
            "active_seconds": 10,
            "wall_seconds": 20,
            "user_messages": 1,
            "tool_calls": 0,
            "tool_errors": 0,
            "primary_model": "claude-sonnet-4-6",
        },
        processor_version=1,
    )
    since = now - timedelta(days=1)

    arrival = repo.sessions_facets(since)
    assert "late@example.com" in {u["value"] for u in arrival["users"]}
    assert "chat" in {s["value"] for s in arrival["sources"]}
    # …and the listing it filters agrees, which is the whole point.
    rows = repo.sessions_list(
        {"since": since, "anchor": "uploaded"},
        sort_col="started_at",
        direction="DESC",
        limit=10,
        offset=0,
    )
    assert "u-9/chat-late.jsonl" in {r["session_file"] for r in rows}

    # The session's own clock still excludes it under the 'started' anchor.
    started = repo.sessions_facets(since, anchor="started")
    assert "late@example.com" not in {u["value"] for u in started["users"]}


def test_the_surface_split_keys_on_the_export_signature_not_the_filename(usage_repo):
    """An exported chat file is named after the id its own turns carry, so
    `chat-<session_id>.jsonl` identifies one. A laptop session someone named
    `chat-notes.jsonl` carries its own id and is NOT an export — the same
    test `services/session_processors/facets.py` applies when deciding which
    driver owns a file, and the two must not disagree about one row."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="s/chat-abc.jsonl", username="a@x", started_at=now, session_id="abc")
    _seed_summary(repo, session_file="s/chat-notes.jsonl", username="a@x", started_at=now, session_id="9f3c-real")
    since = now - timedelta(days=1)

    def _files(source):
        return {
            r["session_file"]
            for r in repo.sessions_list(
                {"since": since, "source": source}, sort_col="started_at", direction="DESC", limit=50, offset=0
            )
        }

    assert _files("chat") == {"s/chat-abc.jsonl"}
    assert _files("cli") == {"s/chat-notes.jsonl"}


def test_a_verdict_filter_is_supported_on_pg_and_refused_on_duckdb(usage_repo):
    """The verdict filter is an EXISTS against `session_facets`, which only
    Postgres has. The DuckDB sibling must REFUSE rather than ignore the key:
    dropping the term would answer with an unfiltered list that looks
    filtered, which is worse than an error. (The API raises the same typed
    error before reaching here; this is the backstop.)"""
    from src.repository_errors import RequiresPostgresBackend

    repo, _raw, backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="v/one.jsonl", username="a@x", started_at=now, session_id="one")
    filters = {"since": now - timedelta(days=1), "outcome": "failed"}

    if backend == "duckdb":
        with pytest.raises(RequiresPostgresBackend):
            repo.sessions_list(filters, sort_col="started_at", direction="DESC", limit=10, offset=0)
        with pytest.raises(RequiresPostgresBackend):
            repo.sessions_count(filters)
        return

    # On Postgres the term is applied: no facet row exists, so nothing matches.
    assert repo.sessions_count(filters) == 0
    assert repo.sessions_count({"since": now - timedelta(days=1), "outcome": "unknown"}) == 1


# ---------------------------------------------------------------------------
# Stage 3 of #2649 — the trend, the spread and the failing tools behind the
# window's headline numbers. All three read the SAME filter set as the
# listing, or the panels would describe a different window than the table.
# ---------------------------------------------------------------------------


def test_the_bucketed_series_groups_by_period_and_model(usage_repo):
    """Grouped by model as well as period for the same reason the KPI is:
    the caller prices each group on its own model, and a pooled token count
    per day would charge a mixed day at one rate."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    _seed_summary(
        repo,
        session_file="t/a.jsonl",
        username="a@x",
        started_at=now,
        session_id="a",
        primary_model="claude-opus-5",
        input_tokens=100,
        tool_calls=4,
        tool_errors=1,
    )
    _seed_summary(
        repo,
        session_file="t/b.jsonl",
        username="a@x",
        started_at=now,
        session_id="b",
        primary_model="claude-haiku-4-5",
        input_tokens=200,
        tool_calls=6,
    )
    _seed_summary(
        repo,
        session_file="t/old.jsonl",
        username="a@x",
        started_at=now - timedelta(days=3),
        session_id="old",
        primary_model="claude-opus-5",
        input_tokens=50,
        tool_calls=2,
    )

    rows = repo.sessions_bucketed_series({"since": now - timedelta(days=7)}, unit="day")
    by_key = {(str(r["bucket"])[:10], r["model"]): r for r in rows}
    today = str(now.date())
    assert by_key[(today, "claude-opus-5")]["sessions"] == 1
    assert by_key[(today, "claude-opus-5")]["tool_errors"] == 1
    assert by_key[(today, "claude-haiku-4-5")]["input_tokens"] == 200
    # The older day is its own bucket, not folded into today.
    assert len({k[0] for k in by_key}) == 2


def test_the_series_honours_the_listing_filters(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="t/keep.jsonl", username="keep@x", started_at=now, session_id="keep")
    _seed_summary(repo, session_file="t/drop.jsonl", username="drop@x", started_at=now, session_id="drop")

    rows = repo.sessions_bucketed_series({"since": now - timedelta(days=1), "username": "keep@x"}, unit="day")
    assert sum(r["sessions"] for r in rows) == 1


def test_duration_percentiles_describe_the_spread(usage_repo):
    """A mean hides the long session that is actually worth opening."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    for i, secs in enumerate([10, 20, 30, 40, 1000]):
        _seed_summary(
            repo, session_file=f"p/{i}.jsonl", username="a@x", started_at=now, session_id=f"p{i}", active_seconds=secs
        )

    p = repo.sessions_duration_percentiles({"since": now - timedelta(days=1)})
    assert p["p50"] == 30
    assert 40 < p["p95"] <= 1000

    # An empty window has no spread to report — None, never 0, which would
    # read as "every session was instant".
    empty = repo.sessions_duration_percentiles({"since": now + timedelta(days=1)})
    assert empty["p50"] is None and empty["p95"] is None


def test_failing_tools_rank_by_failures_within_the_filtered_sessions(usage_repo):
    """Scoped to the sessions the listing is showing, via `session_file` —
    a window-wide tool ranking beside a filtered table describes a different
    population than the one on screen."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="ft/keep.jsonl", username="keep@x", started_at=now, session_id="keep")
    _seed_summary(repo, session_file="ft/other.jsonl", username="other@x", started_at=now, session_id="other")
    repo.upsert_events(
        [
            # (session, tool, errored) — Bash fails twice in the kept session,
            # Read once; the other user's failures must not be counted.
            {
                "id": "e1",
                "session_id": "keep",
                "session_file": "ft/keep.jsonl",
                "username": "keep@x",
                "event_type": "tool_use",
                "tool_name": "Bash",
                "is_error": True,
                "source": "jsonl",
                "occurred_at": now,
            },
            {
                "id": "e2",
                "session_id": "keep",
                "session_file": "ft/keep.jsonl",
                "username": "keep@x",
                "event_type": "tool_use",
                "tool_name": "Bash",
                "is_error": True,
                "source": "jsonl",
                "occurred_at": now,
            },
            {
                "id": "e3",
                "session_id": "keep",
                "session_file": "ft/keep.jsonl",
                "username": "keep@x",
                "event_type": "tool_use",
                "tool_name": "Bash",
                "is_error": False,
                "source": "jsonl",
                "occurred_at": now,
            },
            {
                "id": "e4",
                "session_id": "keep",
                "session_file": "ft/keep.jsonl",
                "username": "keep@x",
                "event_type": "tool_use",
                "tool_name": "Read",
                "is_error": True,
                "source": "jsonl",
                "occurred_at": now,
            },
            {
                "id": "e5",
                "session_id": "other",
                "session_file": "ft/other.jsonl",
                "username": "other@x",
                "event_type": "tool_use",
                "tool_name": "Grep",
                "is_error": True,
                "source": "jsonl",
                "occurred_at": now,
            },
        ],
        processor_version=2,
    )

    tools = repo.sessions_failing_tools({"since": now - timedelta(days=1), "username": "keep@x"}, limit=5)
    assert [t["tool_name"] for t in tools] == ["Bash", "Read"]
    assert tools[0] == {"tool_name": "Bash", "invocations": 3, "errors": 2}
    assert "Grep" not in {t["tool_name"] for t in tools}

    # A tool that never failed is not in a list of failing tools.
    clean = repo.sessions_failing_tools({"since": now + timedelta(days=1)}, limit=5)
    assert clean == []


def test_the_bucket_boundary_is_utc_on_both_engines(usage_repo):
    """Review of #2683. `date_trunc` reads the SESSION time zone, and the
    two backends store this column differently — naive UTC in DuckDB,
    `timestamptz` in Postgres — so the expression that gives UTC on one
    gives local time on the other. Both must land on the same naive-UTC
    boundary, or the API's generated empty buckets match neither.
    """
    repo, _raw, _backend = usage_repo
    # 23:30 UTC: in any zone east of UTC this is already "tomorrow" locally,
    # so a session-zone truncation lands on a different day.
    when = datetime(2026, 3, 10, 23, 30, tzinfo=UTC)
    _seed_summary(repo, session_file="tz/one.jsonl", username="a@x", started_at=when, session_id="tz-one")

    rows = repo.sessions_bucketed_series({"since": when - timedelta(days=1), "anchor": "started"}, unit="day")
    assert rows, "the seeded session must land in a bucket"
    bucket = rows[0]["bucket"]
    assert bucket.tzinfo is None, f"buckets are naive UTC; got {bucket!r}"
    assert (bucket.year, bucket.month, bucket.day) == (2026, 3, 10)
    assert (bucket.hour, bucket.minute) == (0, 0)


def test_every_bucket_carries_its_measured_count(usage_repo):
    """A bucket of unprocessed sessions prices to $0 without this, which is
    a measurement the data does not support — the API draws a gap."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="mc/measured.jsonl", username="a@x", started_at=now, session_id="mc-1")
    _seed_summary(repo, session_file="mc/unmeasured.jsonl", username="a@x", started_at=now, session_id="mc-2")
    repo.upsert_summary(
        {
            "session_file": "mc/measured.jsonl",
            "session_id": "mc-1",
            "username": "a@x",
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "primary_model": "claude-sonnet-4-6",
            "input_tokens": 500,
        },
        processor_version=2,
    )

    rows = repo.sessions_bucketed_series({"since": now - timedelta(days=1)}, unit="day")
    assert rows
    assert sum(r["sessions"] for r in rows) == 2
    assert sum(r["measured_sessions"] for r in rows) == 1


def test_a_closed_window_excludes_what_arrives_after_it(usage_repo):
    """Review of #2683: the KPI endpoint makes four reads, each on its own
    connection, so a session arriving between them was counted by the later
    ones only and the trend stopped summing to the headline. Pinning the
    upper edge once per request makes all four describe one interval."""
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file="cw/before.jsonl",
        username="a@x",
        started_at=now - timedelta(hours=1),
        session_id="cw-before",
    )
    _seed_summary(
        repo,
        session_file="cw/after.jsonl",
        username="a@x",
        started_at=now + timedelta(minutes=5),
        session_id="cw-after",
    )

    window = {"since": now - timedelta(days=1), "anchor": "started"}
    assert repo.sessions_count(window) == 2, "an open window sees both"

    closed = {**window, "until": now}
    assert repo.sessions_count(closed) == 1
    files = {
        r["session_file"]
        for r in repo.sessions_list(closed, sort_col="started_at", direction="DESC", limit=10, offset=0)
    }
    assert files == {"cw/before.jsonl"}
    # And every read that takes the same filters agrees with it.
    series = repo.sessions_bucketed_series(closed, unit="day")
    assert sum(r["sessions"] for r in series) == 1


def test_the_call_total_follows_the_rows_processor_version(usage_repo):
    """Review of #2683. `compute_summary` counted `tool_calls` as native-only
    until 2f1ee29e8 widened it to {tool_use, mcp_call, subagent} and bumped
    USAGE_PROCESSOR_VERSION 9 -> 10, making the other two BREAKDOWNS of it.
    Adding all three is right for a row written before that and double-counts
    every MCP and subagent call on one written after — which inflates the
    denominator of the tool-error rate, the direction that makes a failing
    instance look healthier than it is.
    """
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)

    # Old row: tool_calls is native-only, so the breakdowns add to it.
    repo.upsert_summary(
        {
            "session_file": "pv/old.jsonl",
            "session_id": "pv-old",
            "username": "a@x",
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "tool_calls": 2,
            "mcp_calls": 18,
            "subagent_dispatches": 1,
            "tool_errors": 3,
        },
        processor_version=9,
    )
    # A v10 row is ALSO native-only: two branches bumped 9 -> 10 at the same
    # time and the merge that reconciled them landed the widened definition
    # at 11, so v10 carries either meaning and only v11+ is inclusive.
    repo.upsert_summary(
        {
            "session_file": "pv/ambiguous.jsonl",
            "session_id": "pv-ambiguous",
            "username": "a@x",
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "tool_calls": 2,
            "mcp_calls": 18,
            "subagent_dispatches": 1,
            "tool_errors": 3,
        },
        processor_version=10,
    )
    # Current row: tool_calls already counts all three kinds.
    repo.upsert_summary(
        {
            "session_file": "pv/new.jsonl",
            "session_id": "pv-new",
            "username": "a@x",
            "started_at": now,
            "ended_at": now,
            "uploaded_at": now,
            "tool_calls": 21,
            "mcp_calls": 18,
            "subagent_dispatches": 1,
            "tool_errors": 3,
        },
        processor_version=11,
    )

    window = {"since": now - timedelta(days=1)}
    rows = {
        r["session_file"]: r
        for r in repo.sessions_list(window, sort_col="started_at", direction="DESC", limit=10, offset=0)
    }
    # Both sessions really made 21 calls; only the bookkeeping differs.
    assert rows["pv/old.jsonl"]["tool_calls_total"] == 21
    assert rows["pv/ambiguous.jsonl"]["tool_calls_total"] == 21
    assert rows["pv/new.jsonl"]["tool_calls_total"] == 21

    # And the KPI denominator counts 63, not 90.
    kpis = repo.sessions_kpis(window)
    assert kpis["tool_calls_total"] == 63


# ---------------------------------------------------------------------------
# Stage 4 of #2649 — what a HUMAN decided about a session. `session_annotations`
# is Postgres-only (0138), so these follow the verdict filter's contract: PG
# applies them, DuckDB refuses rather than answering an unfiltered list.
# ---------------------------------------------------------------------------


def _annotate(session_file: str, **fields):
    from src.repositories import session_annotations_repo

    return session_annotations_repo().upsert(session_file, actor_id="u1", actor_email="a@x", **fields)


def test_annotation_filters_are_supported_on_pg_and_refused_on_duckdb(usage_repo):
    from src.repository_errors import RequiresPostgresBackend

    repo, _raw, backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="an/one.jsonl", username="a@x", started_at=now, session_id="an-one")
    since = now - timedelta(days=1)

    if backend == "duckdb":
        for filters in (
            {"since": since, "tag": "billing"},
            {"since": since, "review": "needs_review"},
            {"since": since, "rating": "bad"},
        ):
            with pytest.raises(RequiresPostgresBackend):
                repo.sessions_list(filters, sort_col="started_at", direction="DESC", limit=10, offset=0)
            with pytest.raises(RequiresPostgresBackend):
                repo.sessions_count(filters)
        return

    _annotate("an/one.jsonl", tags=["billing", "escalation"], rating="bad", review_state="reviewed")
    assert repo.sessions_count({"since": since, "tag": "billing"}) == 1
    assert repo.sessions_count({"since": since, "tag": "bill"}) == 0, "a tag match is exact, not a prefix"
    assert repo.sessions_count({"since": since, "rating": "bad"}) == 1
    assert repo.sessions_count({"since": since, "rating": "good"}) == 0
    assert repo.sessions_count({"since": since, "review": "reviewed"}) == 1
    assert repo.sessions_count({"since": since, "review": "unreviewed"}) == 0


def test_unreviewed_covers_the_session_nobody_has_touched(usage_repo):
    """Two different absences — no annotation at all, and one that says
    nothing about review — are the same answer to "has anybody looked"."""
    repo, _raw, backend = usage_repo
    if backend == "duckdb":
        pytest.skip("session_annotations is Postgres-only")
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="un/none.jsonl", username="a@x", started_at=now, session_id="un-none")
    _seed_summary(repo, session_file="un/tagged.jsonl", username="a@x", started_at=now, session_id="un-tagged")
    _annotate("un/tagged.jsonl", tags=["noise"])  # tagged, but never reviewed
    since = now - timedelta(days=1)

    files = {
        r["session_file"]
        for r in repo.sessions_list(
            {"since": since, "review": "unreviewed"}, sort_col="started_at", direction="DESC", limit=10, offset=0
        )
    }
    assert files == {"un/none.jsonl", "un/tagged.jsonl"}


def test_the_review_queue_holds_what_the_extraction_flagged(usage_repo):
    """The queue is not merely a stored flag: a conversation the extraction
    itself flagged is waiting for a human whether or not anyone pressed a
    button, and what removes it is somebody saying "reviewed"."""
    repo, _raw, backend = usage_repo
    if backend == "duckdb":
        pytest.skip("session_facets and session_annotations are Postgres-only")
    from src.repositories import session_facets_repo

    now = datetime.now(UTC)
    for name, thread in (("flagged", "q-flagged"), ("clean", "q-clean"), ("asked", "q-asked")):
        _seed_summary(repo, session_file=f"q/{name}.jsonl", username="a@x", started_at=now, session_id=thread)

    def _facet(thread_id: str, *, confidence: float, label: str | None):
        session_facets_repo().upsert(
            {
                "source": "analyst",
                "thread_id": thread_id,
                "conversation_start": now,
                "conversation_end": now,
                "extracted_at": now,
                "model": "claude-haiku-4-5",
                "prompt_version": 1,
                "task_succeeded": True,
                "task_category": "analysis",
                "task_label": label,
                "task_summary": "something",
                "task_success_confidence": confidence,
                "success_signal_source": "llm_verdict",
            }
        )

    _facet("q-flagged", confidence=0.2, label="Low confidence one")  # trips low_confidence
    _facet("q-clean", confidence=0.95, label="Clean one")
    _facet("q-asked", confidence=0.95, label="Clean but asked about")
    _annotate("q/asked.jsonl", review_state="needs_review")

    since = now - timedelta(days=1)

    def _queue():
        return {
            r["session_file"]
            for r in repo.sessions_list(
                {"since": since, "review": "needs_review"},
                sort_col="started_at",
                direction="DESC",
                limit=10,
                offset=0,
            )
        }

    # The machine flagged one; a human asked about another; the clean one waits for nobody.
    assert _queue() == {"q/flagged.jsonl", "q/asked.jsonl"}

    # Signing off takes the machine-flagged one out — without editing the facet.
    _annotate("q/flagged.jsonl", review_state="reviewed")
    assert _queue() == {"q/asked.jsonl"}


def test_the_queue_uses_the_audit_pages_own_definition_of_flagged(usage_repo):
    """One definition, compiled — not restated. If these drift, the queue
    and /admin/session-analysis disagree about which rows are flagged and
    nothing says which is right."""
    _repo, _raw, backend = usage_repo
    if backend == "duckdb":
        pytest.skip("session_facets is Postgres-only")
    from src.repositories import session_facets_repo
    from src.repositories.session_facets_pg import SessionFacetsPgRepository, any_flag_sql

    now = datetime.now(UTC)
    session_facets_repo().upsert(
        {
            "source": "analyst",
            "thread_id": "flagsql-1",
            "conversation_start": now,
            "conversation_end": now,
            "extracted_at": now,
            "model": "claude-haiku-4-5",
            "prompt_version": 1,
            "task_succeeded": True,
            "task_category": "analysis",
            "task_label": "Labeled",
            "task_summary": "summarized",
            "task_success_confidence": SessionFacetsPgRepository.LOW_CONFIDENCE_BELOW - 0.1,
            "success_signal_source": "llm_verdict",
        }
    )
    sql = any_flag_sql()
    # The compiled predicate carries the same thresholds the audit page uses…
    assert str(SessionFacetsPgRepository.LOW_CONFIDENCE_BELOW) in sql
    # …and selects the row the drill-through's own `flag='any'` selects.
    rows = session_facets_repo().list_facets(source=None, category=None, succeeded=None, flag="any", limit=50, offset=0)
    assert "flagsql-1" in {r["thread_id"] for r in rows}


# ---------------------------------------------------------------------------
# summary_active_days_by_user — /me/activity's "Your activity" strip and the
# activity_leaderboard community section. Sibling of summary_top_users /
# summary_dau (per-user activity over usage_session_summary rather than
# usage_events).
# ---------------------------------------------------------------------------


def test_active_days_counts_distinct_calendar_dates_not_sessions(usage_repo):
    """Two sessions on the same day count as one active day; a session on a
    different day adds a second."""
    repo, _raw, _backend = usage_repo
    day1 = datetime(2026, 9, 1, 9, 0, tzinfo=UTC)
    day1_later = datetime(2026, 9, 1, 20, 0, tzinfo=UTC)
    day2 = datetime(2026, 9, 2, 9, 0, tzinfo=UTC)
    _seed_summary(repo, session_file="ad/1.jsonl", username="ivan", user_id="u-ivan", started_at=day1)
    _seed_summary(repo, session_file="ad/2.jsonl", username="ivan", user_id="u-ivan", started_at=day1_later)
    _seed_summary(repo, session_file="ad/3.jsonl", username="ivan", user_id="u-ivan", started_at=day2)

    since = datetime(2026, 8, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since)
    row = next(r for r in rows if r["user_id"] == "u-ivan")
    assert row["active_days"] == 2
    assert row["sessions"] == 3


def test_active_days_respects_the_since_cutoff(usage_repo):
    """A session before ``since`` does not count toward the window."""
    repo, _raw, _backend = usage_repo
    in_window = datetime(2026, 9, 10, tzinfo=UTC)
    out_of_window = datetime(2026, 1, 1, tzinfo=UTC)
    _seed_summary(repo, session_file="ad/w1.jsonl", username="mona", user_id="u-mona", started_at=in_window)
    _seed_summary(repo, session_file="ad/w2.jsonl", username="mona", user_id="u-mona", started_at=out_of_window)

    since = datetime(2026, 9, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since)
    row = next(r for r in rows if r["user_id"] == "u-mona")
    assert row["active_days"] == 1
    assert row["sessions"] == 1


def test_active_days_aggregates_prompts_and_tool_variety(usage_repo):
    """``prompts`` sums user_messages, ``prompted_sessions`` counts sessions
    with at least one, and ``tools_used`` sums each session's own
    distinct_tools count."""
    repo, _raw, _backend = usage_repo
    now = datetime(2026, 9, 5, tzinfo=UTC)
    _seed_summary(
        repo,
        session_file="ad/p1.jsonl",
        username="dev",
        user_id="u-dev",
        started_at=now,
        user_messages=5,
        distinct_tools=2,
        input_tokens=100,
        output_tokens=20,
        cache_read_tokens=1000,
        cache_creation_tokens=30,
    )
    _seed_summary(
        repo,
        session_file="ad/p2.jsonl",
        username="dev",
        user_id="u-dev",
        started_at=now,
        user_messages=0,
        distinct_tools=0,
    )
    _seed_summary(
        repo,
        session_file="ad/p3.jsonl",
        username="dev",
        user_id="u-dev",
        started_at=now,
        user_messages=3,
        distinct_tools=1,
        input_tokens=50,
    )

    since = datetime(2026, 9, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since)
    row = next(r for r in rows if r["user_id"] == "u-dev")
    assert row["prompts"] == 8
    assert row["prompted_sessions"] == 2
    assert row["tools_used"] == 3
    assert row["tokens"] == 1200


def test_a_session_counts_on_every_day_from_start_to_end(usage_repo):
    repo, _raw, _backend = usage_repo
    _seed_summary(
        repo,
        session_file="ad/span.jsonl",
        username="olga",
        user_id="u-olga",
        started_at=datetime(2026, 9, 1, 10, 0, tzinfo=UTC),
        ended_at=datetime(2026, 9, 3, 8, 0, tzinfo=UTC),
        input_tokens=40,
        output_tokens=2,
    )

    since = datetime(2026, 8, 1, tzinfo=UTC)
    row = repo.summary_active_days_by_user(since, user_id="u-olga")[0]
    assert (row["active_days"], row["sessions"], row["tokens"]) == (3, 1, 42)
    assert repo.summary_activity_by_day("u-olga", since) == [
        {"day": "2026-09-01", "sessions": 1, "prompts": 0},
        {"day": "2026-09-02", "sessions": 1, "prompts": 0},
        {"day": "2026-09-03", "sessions": 1, "prompts": 0},
    ]


def test_a_session_started_before_the_window_counts_its_days_inside_it(usage_repo):
    repo, _raw, _backend = usage_repo
    _seed_summary(
        repo,
        session_file="ad/long.jsonl",
        username="pavel",
        user_id="u-pavel",
        started_at=datetime(2026, 8, 20, tzinfo=UTC),
        ended_at=datetime(2026, 9, 2, 12, 0, tzinfo=UTC),
        user_messages=4,
        distinct_tools=3,
        input_tokens=500,
    )

    since = datetime(2026, 9, 1, tzinfo=UTC)
    row = repo.summary_active_days_by_user(since, user_id="u-pavel")[0]
    assert (row["active_days"], row["sessions"], row["tools_used"]) == (2, 1, 3)
    assert (row["prompts"], row["prompted_sessions"], row["tokens"]) == (0, 0, 0)
    assert [(d["day"], d["prompts"]) for d in repo.summary_activity_by_day("u-pavel", since)] == [
        ("2026-09-01", 0),
        ("2026-09-02", 0),
    ]


def test_active_days_excludes_sessions_with_no_user_id(usage_repo):
    """Legacy rows with no ``user_id`` are excluded — same rule as
    ``list_sessions_for_user_self``."""
    repo, _raw, _backend = usage_repo
    now = datetime(2026, 9, 5, tzinfo=UTC)
    _seed_summary(repo, session_file="ad/legacy.jsonl", username="ghost", user_id=None, started_at=now)

    since = datetime(2026, 9, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since)
    assert all(r["user_id"] for r in rows)
    assert not any(r["sessions"] and r["user_id"] is None for r in rows)


def test_active_days_user_id_filter_narrows_to_one_row(usage_repo):
    """Passing ``user_id`` returns only that user's row — the shape the
    self-scoped strip needs without scanning every user."""
    repo, _raw, _backend = usage_repo
    now = datetime(2026, 9, 5, tzinfo=UTC)
    _seed_summary(repo, session_file="ad/f1.jsonl", username="a", user_id="u-a", started_at=now)
    _seed_summary(repo, session_file="ad/f2.jsonl", username="b", user_id="u-b", started_at=now)

    since = datetime(2026, 9, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since, user_id="u-a")
    assert {r["user_id"] for r in rows} == {"u-a"}


def test_active_days_returns_no_row_for_a_user_with_no_sessions_in_window(usage_repo):
    repo, _raw, _backend = usage_repo
    since = datetime(2026, 9, 1, tzinfo=UTC)
    rows = repo.summary_active_days_by_user(since, user_id="u-nobody")
    assert rows == []


def test_tokens_top_sessions_since_narrows_to_the_window(usage_repo):
    """``since`` keeps a session started at or after it and drops an older
    one, on both backends; ``since=None`` stays the lifetime read. The
    Activity center's Tokens view passes its period here, so a lifetime
    heaviest-session under a 7-day label was a contradiction (Devin Review
    on #2756)."""
    repo, _raw, _backend = usage_repo
    recent = datetime(2026, 9, 20, 12, 0, tzinfo=UTC)
    old = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    _seed_summary(
        repo, session_file="tw/recent.jsonl", username="tia", user_id="uid-tia", started_at=recent, input_tokens=10
    )
    _seed_summary(
        repo, session_file="tw/old.jsonl", username="tia", user_id="uid-tia", started_at=old, input_tokens=999
    )

    lifetime = [r["session_file"] for r in repo.tokens_top_sessions("uid-tia")]
    assert lifetime == ["tw/old.jsonl", "tw/recent.jsonl"]

    windowed = [r["session_file"] for r in repo.tokens_top_sessions("uid-tia", since=datetime(2026, 9, 1, tzinfo=UTC))]
    assert windowed == ["tw/recent.jsonl"]

    # An exact-boundary start is inside the window (>=, not >).
    at_boundary = [r["session_file"] for r in repo.tokens_top_sessions("uid-tia", since=recent)]
    assert at_boundary == ["tw/recent.jsonl"]


def test_tokens_daily_series_since_is_the_windows_opening_instant(usage_repo):
    """``since`` replaces the rolling cutoff on both backends: a session at
    the boundary is in, one a second earlier is out — the Activity center's
    calendar-day window (Devin Review on #2756)."""
    repo, _raw, _backend = usage_repo
    boundary = datetime(2026, 9, 18, 0, 0, tzinfo=UTC)
    _seed_summary(
        repo, session_file="ds/at.jsonl", username="ola", user_id="uid-ola", started_at=boundary, input_tokens=5
    )
    _seed_summary(
        repo,
        session_file="ds/before.jsonl",
        username="ola",
        user_id="uid-ola",
        started_at=boundary - timedelta(seconds=1),
        input_tokens=7,
    )
    days = repo.tokens_daily_series("uid-ola", 7, since=boundary)
    assert [d["day"] for d in days] == ["2026-09-18"]
    assert days[0]["input"] == 5
    assert days[0]["sessions"] == 1


class TestBothBackendsCoverTheListingVocabulary:
    """Review of #2690. Saved-view validation used to import
    `usage_pg._SESSION_SORT_KEYS` — one backend's private name — which tied
    the saved-view contract to the Postgres implementation on a page that
    serves both. The names now live in `src/session_listing.py`, and this is
    what keeps that from becoming a third, drifting copy."""

    def test_the_postgres_map_covers_exactly_the_public_keys(self):
        from src.repositories.usage_pg import _SESSION_SORT_KEYS
        from src.session_listing import SESSION_SORT_KEYS

        assert set(_SESSION_SORT_KEYS) == set(SESSION_SORT_KEYS)

    def test_the_duckdb_map_covers_exactly_the_public_keys(self):
        from src.repositories.usage import UsageRepository
        from src.session_listing import SESSION_SORT_KEYS

        assert set(UsageRepository._SESSION_SORT_KEYS) == set(SESSION_SORT_KEYS)

    def test_the_default_sort_is_one_the_backends_can_serve(self):
        from src.session_listing import (
            DEFAULT_SESSION_SORT,
            SESSION_SORT_DIRECTIONS,
            SESSION_SORT_KEYS,
        )

        column, _, direction = DEFAULT_SESSION_SORT.partition(":")
        assert column in SESSION_SORT_KEYS
        assert direction in SESSION_SORT_DIRECTIONS


def _seed_turns(repo, backend, session_file, turns):
    if backend != "pg":
        return
    from src.repositories import usage_turns_repo

    usage_turns_repo().insert_batch(
        [
            {
                "session_file": session_file,
                "turn_uuid": f"{session_file}#{n}",
                "model": model,
                "input_tokens": i,
                "output_tokens": o,
                "cache_read_tokens": cr,
                "cache_creation_tokens": cc,
            }
            for n, (model, i, o, cr, cc) in enumerate(turns)
        ]
    )


def _mixed_session(repo, backend, *, session_file="pm/mixed.jsonl", turn_key=None, turns=None, **seed):
    now = datetime.now(UTC)
    _seed_summary(
        repo,
        session_file=session_file,
        username="a@x",
        started_at=now,
        primary_model="claude-opus-4-7",
        input_tokens=300,
        output_tokens=30,
        cache_read_tokens=40,
        cache_creation_tokens=8,
        **seed,
    )
    _seed_turns(
        repo,
        backend,
        turn_key or session_file,
        turns
        or [
            ("claude-opus-4-7", 100, 10, 40, 0),
            ("claude-haiku-4-5", 150, 15, 0, 8),
            ("claude-haiku-4-5", 50, 5, 0, 0),
        ],
    )
    return {"since": now - timedelta(days=1)}


def _strip(groups):
    return sorted(
        (
            g["model"],
            g["basis"],
            g["input_tokens"],
            g["output_tokens"],
            g["cache_read_tokens"],
            g["cache_creation_tokens"],
            g["measured_sessions"],
        )
        for g in groups
    )


def test_priced_groups_without_turns_price_each_session_at_its_primary_model(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(
        repo, session_file="pg/a.jsonl", username="a@x", started_at=now, primary_model="claude-opus-4-7", input_tokens=5
    )
    _seed_summary(
        repo,
        session_file="pg/b.jsonl",
        username="a@x",
        started_at=now,
        primary_model="claude-haiku-4-5",
        output_tokens=7,
    )
    _seed_summary(repo, session_file="pg/blank.jsonl", username="a@x", started_at=now, primary_model="claude-haiku-4-5")
    filters = {"since": now - timedelta(days=1)}

    assert _strip(repo.sessions_priced_token_groups(filters)) == [
        ("claude-haiku-4-5", "primary_model", 0, 7, 0, 0, 1),
        ("claude-opus-4-7", "primary_model", 5, 0, 0, 0, 1),
    ]
    assert {g["bucket"] for g in repo.sessions_priced_token_groups(filters)} == {None}
    daily = repo.sessions_priced_token_groups(filters, unit="day")
    assert _strip(daily) == _strip(repo.sessions_priced_token_groups(filters))
    assert {g["bucket"] for g in daily} == {g["bucket"] for g in repo.sessions_bucketed_series(filters, unit="day")}
    assert repo.sessions_cost_basis_counts(filters, ["claude-haiku-4-5"]) == {
        "per_model_sessions": 0,
        "default_priced_sessions": 1,
    }
    assert repo.sessions_cost_basis_counts(filters, []) == {"per_model_sessions": 0, "default_priced_sessions": 0}
    assert repo.sessions_model_split(["pg/a.jsonl", "pg/b.jsonl"]) == {}
    assert repo.sessions_model_split([]) == {}


def test_priced_groups_refuse_an_unknown_unit(usage_repo):
    repo, _raw, _backend = usage_repo
    with pytest.raises(ValueError):
        repo.sessions_priced_token_groups({}, unit="fortnight")


def test_a_reconciled_mixed_model_session_is_priced_per_model(usage_repo):
    """Postgres holds the turns, so a session that switched models is billed
    per model. DuckDB has no turns and keeps the whole session on its
    primary model — the approximation the honesty marker names."""
    repo, _raw, backend = usage_repo
    filters = _mixed_session(repo, backend)

    groups = _strip(repo.sessions_priced_token_groups(filters))
    split = repo.sessions_model_split(["pm/mixed.jsonl"])
    counts = repo.sessions_cost_basis_counts(filters, [])
    if backend == "pg":
        assert groups == [
            ("claude-haiku-4-5", "per_model", 200, 20, 0, 8, 1),
            ("claude-opus-4-7", "per_model", 100, 10, 40, 0, 1),
        ]
        assert [m["model"] for m in split["pm/mixed.jsonl"]] == ["claude-haiku-4-5", "claude-opus-4-7"]
        assert split["pm/mixed.jsonl"][0] == {
            "model": "claude-haiku-4-5",
            "input_tokens": 200,
            "output_tokens": 20,
            "cache_read_tokens": 0,
            "cache_creation_tokens": 8,
        }
        assert counts["per_model_sessions"] == 1
    else:
        assert groups == [("claude-opus-4-7", "primary_model", 300, 30, 40, 8, 1)]
        assert split == {}
        assert counts["per_model_sessions"] == 0


def test_turns_that_do_not_add_up_keep_the_primary_model(usage_repo):
    """A split that does not reconcile to the summary's own counters is a
    partial record, and pricing it would bill a number nobody measured."""
    repo, _raw, backend = usage_repo
    filters = _mixed_session(
        repo,
        backend,
        turns=[("claude-opus-4-7", 100, 10, 40, 0), ("claude-haiku-4-5", 150, 15, 0, 8)],
    )

    assert _strip(repo.sessions_priced_token_groups(filters)) == [
        ("claude-opus-4-7", "primary_model", 300, 30, 40, 8, 1)
    ]
    assert repo.sessions_model_split(["pm/mixed.jsonl"]) == {}
    assert repo.sessions_cost_basis_counts(filters, [])["per_model_sessions"] == 0


def test_a_chat_export_finds_its_turns_under_the_bare_file_name(usage_repo):
    """The chat manager keys live turns `chat-<id>.jsonl`; the export's
    summary is `<dir>/chat-<id>.jsonl`."""
    repo, _raw, backend = usage_repo
    filters = _mixed_session(
        repo, backend, session_file="dir/chat-abc.jsonl", turn_key="chat-abc.jsonl", session_id="abc"
    )

    bases = {g["basis"] for g in repo.sessions_priced_token_groups(filters)}
    assert bases == ({"per_model"} if backend == "pg" else {"primary_model"})
    assert bool(repo.sessions_model_split(["dir/chat-abc.jsonl"])) is (backend == "pg")


def test_two_exports_of_one_chat_fall_back_even_when_only_one_is_in_view(usage_repo):
    repo, _raw, backend = usage_repo
    filters = _mixed_session(
        repo, backend, session_file="dir/chat-abc.jsonl", turn_key="chat-abc.jsonl", session_id="abc"
    )
    _seed_summary(
        repo,
        session_file="archive/chat-abc.jsonl",
        username="a@x",
        session_id="abc",
        started_at=datetime.now(UTC) - timedelta(days=30),
        primary_model="claude-opus-4-7",
        input_tokens=300,
        output_tokens=30,
        cache_read_tokens=40,
        cache_creation_tokens=8,
    )

    assert {g["basis"] for g in repo.sessions_priced_token_groups(filters)} == {"primary_model"}
    assert repo.sessions_model_split(["dir/chat-abc.jsonl"]) == {}
    assert repo.sessions_cost_basis_counts(filters, [])["per_model_sessions"] == 0


def test_a_session_on_two_unpriced_models_is_counted_once(usage_repo):
    repo, _raw, backend = usage_repo
    filters = _mixed_session(
        repo,
        backend,
        turns=[("mystery-a", 100, 10, 40, 0), ("mystery-b", 200, 20, 0, 8)],
    )
    unpriced = ["mystery-a", "mystery-b"] if backend == "pg" else ["claude-opus-4-7"]

    assert repo.sessions_cost_basis_counts(filters, unpriced)["default_priced_sessions"] == 1


def _seed_ranking_audit(repo, conn, backend, *, user_id, resource, ts, result="success", action="query.local"):
    import uuid as _uuid

    row_id = str(_uuid.uuid4())
    if backend == "duckdb":
        conn.execute(
            "INSERT INTO audit_log (id, timestamp, user_id, action, resource, result) VALUES (?, ?, ?, ?, ?, ?)",
            [row_id, ts, user_id, action, resource, result],
        )
    else:
        with repo._engine.begin() as c:
            c.execute(
                sa.text(
                    "INSERT INTO audit_log (id, timestamp, user_id, action, resource, result) "
                    "VALUES (:id, :ts, :uid, :action, :resource, :result)"
                ),
                {"id": row_id, "ts": ts, "uid": user_id, "action": action, "resource": resource, "result": result},
            )


def test_table_usage_ranking_is_per_caller_windowed_and_ranked_by_success(usage_repo):
    repo, conn, backend = usage_repo
    start = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    since, until = start - timedelta(days=90), start

    def seed(**kw):
        _seed_ranking_audit(repo, conn, backend, **kw)

    for hours, result in ((1, "success"), (2, "success"), (3, "error.sql")):
        seed(user_id="alice", resource="table:orders", ts=start - timedelta(hours=hours), result=result)
    seed(user_id="alice", resource="table:sessions", ts=start - timedelta(hours=4))
    seed(user_id="bob", resource="table:sessions", ts=start - timedelta(hours=5))
    seed(user_id="bob", resource="table:sessions", ts=start - timedelta(hours=6), action="query.remote")
    seed(user_id="alice", resource="table:late", ts=start + timedelta(minutes=1))
    seed(user_id="alice", resource="table:old", ts=start - timedelta(days=91))
    seed(user_id="alice", resource="adhoc", ts=start - timedelta(hours=1))
    seed(user_id="alice", resource="table:snap", ts=start - timedelta(hours=1), action="snapshot.create")

    mine = repo.table_usage_ranking(since=since, until=until, user_id="alice")
    assert [(r["table_id"], r["queries"], r["failed"]) for r in mine] == [("orders", 3, 1), ("sessions", 1, 0)]

    everyone = repo.table_usage_ranking(since=since, until=until)
    assert [(r["table_id"], r["queries"]) for r in everyone] == [("sessions", 3), ("orders", 3)]

    assert repo.table_usage_ranking(since=since, until=until, user_id="nobody") == []


def test_table_usage_ranking_folds_spellings_onto_the_registry_id_inside_a_half_open_window(usage_repo):
    repo, conn, backend = usage_repo
    start = datetime(2026, 9, 1, 12, 0, tzinfo=UTC)
    since, until = start - timedelta(days=90), start
    _seed_registered_table(repo, backend, conn, "orders_eu", bucket="sales", source_table="orders")

    def seed(resource, ts):
        _seed_ranking_audit(repo, conn, backend, user_id="alice", resource=resource, ts=ts)

    seed("table:orders_eu", start - timedelta(hours=1))
    seed("table:ORDERS_EU", start - timedelta(hours=2))
    seed("table:bq.sales.orders", start - timedelta(hours=3))
    seed("table:sales.orders", start - timedelta(hours=4))
    seed("table:orders_eu", since)
    seed("table:orders_eu", until)
    seed("table:elsewhere.orders", start - timedelta(hours=5))

    ranked = repo.table_usage_ranking(since=since, until=until, user_id="alice")

    assert [(r["table_id"], r["queries"], r["registered"]) for r in ranked] == [
        ("orders_eu", 5, True),
        ("elsewhere.orders", 1, False),
    ]


def test_session_keys_for_user_matches_the_user_and_their_directories(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="u-1/a.jsonl", username="a@x", session_id="sid-a", user_id="u-1", started_at=now)
    _seed_summary(repo, session_file="alice/old.jsonl", username="alice", session_id="sid-old", started_at=now)
    _seed_summary(repo, session_file="alice_b/x.jsonl", username="alice_b", session_id="sid-x", started_at=now)
    _seed_summary(repo, session_file="u-2/b.jsonl", username="b@x", session_id="sid-b", user_id="u-2", started_at=now)

    _seed_summary(repo, session_file="u-1/B.jsonl", username="a@x", session_id="sid-B", user_id="u-1", started_at=now)

    assert repo.session_keys_for_user("u-1") == [("u-1/B.jsonl", "sid-B"), ("u-1/a.jsonl", "sid-a")]
    assert repo.session_keys_for_user("u-1", ["alice"]) == [
        ("alice/old.jsonl", "sid-old"),
        ("u-1/B.jsonl", "sid-B"),
        ("u-1/a.jsonl", "sid-a"),
    ]


def test_session_ids_claimed_by_other_files_ignores_the_files_being_purged(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="u-1/a.jsonl", username="a@x", session_id="shared", started_at=now)
    _seed_summary(repo, session_file="u-1/b.jsonl", username="a@x", session_id="shared", started_at=now)
    _seed_summary(repo, session_file="u-1/c.jsonl", username="a@x", session_id="alone", started_at=now)

    assert repo.session_ids_claimed_by_other_files(["shared", "alone", "unknown"], ["u-1/a.jsonl", "u-1/c.jsonl"]) == {
        "shared"
    }
    assert repo.session_ids_claimed_by_other_files(["shared"], ["u-1/a.jsonl", "u-1/b.jsonl"]) == set()
    assert repo.session_ids_claimed_by_other_files(["alone"], []) == {"alone"}
    assert repo.session_ids_claimed_by_other_files([], ["u-1/a.jsonl"]) == set()


def test_purge_for_user_removes_that_users_events_and_summaries_only(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="u-1/a.jsonl", username="a@x", user_id="u-1", started_at=now)
    _seed_summary(repo, session_file="u-2/b.jsonl", username="b@x", user_id="u-2", started_at=now)
    _seed_event(repo, event_id="e1", username="a@x", session_file="u-1/a.jsonl", occurred_at=now, user_id="u-1")
    _seed_event(repo, event_id="e2", username="b@x", session_file="u-2/b.jsonl", occurred_at=now, user_id="u-2")
    repo.emit_server_event(event_type="stack.subscribe", user_id="u-1", username="a@x")

    assert repo.purge_for_user("u-1") == 2

    assert repo.count_events() == 1
    assert repo.get_session_summary("u-1/a.jsonl") is None
    assert repo.get_session_summary("u-2/b.jsonl") is not None


def test_purge_for_session_counts_the_events_it_removed(usage_repo):
    repo, _raw, _backend = usage_repo
    now = datetime.now(UTC)
    _seed_summary(repo, session_file="u-1/a.jsonl", username="a@x", user_id="u-1", started_at=now)
    _seed_summary(repo, session_file="u-1/b.jsonl", username="a@x", user_id="u-1", started_at=now)
    _seed_event(repo, event_id="e1", username="a@x", session_file="u-1/a.jsonl", occurred_at=now)
    _seed_event(repo, event_id="e2", username="a@x", session_file="u-1/a.jsonl", occurred_at=now, tool_name="Edit")
    _seed_event(repo, event_id="e3", username="a@x", session_file="u-1/b.jsonl", occurred_at=now)

    assert repo.purge_for_session("u-1/a.jsonl") == 2
    assert repo.purge_for_session("u-1/a.jsonl") == 0

    assert repo.count_events() == 1
    assert repo.get_session_summary("u-1/a.jsonl") is None
    assert repo.get_session_summary("u-1/b.jsonl") is not None


def test_activity_top_skills_keeps_one_marketplace_attribution_per_skill(usage_repo):
    repo, _raw, _backend = usage_repo
    events = [
        ("a", "grpn:design", "curated", "grpn", "u-1"),
        ("b", "grpn:design", "builtin", None, "u-2"),
        ("c", "grpn:design", "curated", "grpn", "u-2"),
        ("d", "flea:xlsx-by-al", "flea", None, "u-1"),
        ("e", "split", "curated", "one", "u-1"),
        ("f", "split", "curated", "two", "u-1"),
    ]
    repo.upsert_events(
        [
            {
                **_session_event(event_id, "u/skills.jsonl", source=source, ref_id=ref_id),
                "event_type": "tool_use",
                "command_name": None,
                "skill_name": skill,
                "user_id": user_id,
            }
            for event_id, skill, source, ref_id, user_id in events
        ],
        processor_version=14,
    )

    rows = repo.activity_top_skills(datetime(2026, 5, 1, tzinfo=UTC), limit=10, min_users=1)

    assert rows == [
        {"skill_name": "grpn:design", "invocations": 3, "distinct_users": 2, "source": "curated", "ref_id": "grpn"},
        {"skill_name": "split", "invocations": 2, "distinct_users": 1, "source": None, "ref_id": None},
        {"skill_name": "flea:xlsx-by-al", "invocations": 1, "distinct_users": 1, "source": "flea", "ref_id": None},
    ]
