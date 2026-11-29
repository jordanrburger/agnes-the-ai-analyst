"""/api/me/stats/* — per-user dashboard endpoints.

Coverage:
- All four endpoints scope rows to ``user["id"]`` so user A cannot read
  user B's data (gates are server-side; the page renders a shell with no
  caller-scope params). Summary rows are seeded the way the pipeline
  writes them: ``username`` = display email, ``user_id`` = account id.
- Empty user returns zero-counts / empty arrays, not 500.
- Tokens aggregates daily series, by-model, top-N, and lifetime totals
  from a seeded sample.
- Sync activity surfaces both ``manifest.fetch`` and ``sync.trigger``,
  filtered to caller.
- GET /api/sync/manifest writes the ``manifest.fetch`` audit row.
"""
from __future__ import annotations


import pytest
from fastapi import Response

from src.repositories.audit import AuditRepository


@pytest.fixture
def stats_conn(tmp_path, monkeypatch):
    """Point the singleton ``get_system_db`` at an isolated per-test DB.

    Endpoints in ``app.api.me_stats`` now resolve their repos through the
    factory in ``src.repositories``, which calls ``get_system_db()``. The
    test fixture must therefore mutate the global singleton (not just
    open a new file by itself) so endpoint-side reads see the same rows
    the test writes.
    """
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state_dir = tmp_path / "state"
    state_dir.mkdir(exist_ok=True)
    from src.db import close_system_db, get_system_db
    close_system_db()
    conn = get_system_db()
    return conn


def _seed_user(conn, *, uid, email):
    conn.execute(
        "INSERT INTO users (id, email, active, onboarded) VALUES (?, ?, TRUE, TRUE)",
        [uid, email],
    )


def _seed_session(conn, *, sf, user_id, username=None, started_sql,
                  model="claude-opus-4-7",
                  user_messages=0, tool_calls=0,
                  input_tokens=0, output_tokens=0,
                  cache_read=0, cache_creation=0):
    """Insert a summary row the way ``session_pipeline.runner`` writes it:
    ``user_id`` is the account id every self-scoped read filters on, and
    ``username`` is the display email (v60 canonicalization)."""
    conn.execute(
        f"""
        INSERT INTO usage_session_summary
          (session_file, session_id, username, user_id, started_at, ended_at,
           active_seconds, wall_seconds, user_messages, assistant_messages,
           tool_calls, tool_errors, skill_invocations, subagent_dispatches,
           mcp_calls, slash_commands, distinct_tools, distinct_skills,
           primary_model, input_tokens, output_tokens, cache_read_tokens,
           cache_creation_tokens, processor_version)
        VALUES (?, ?, ?, ?, {started_sql}, {started_sql},
                10, 30, ?, ?, ?, 0, 0, 0, 0, 0, 0, 0, ?, ?, ?, ?, ?, 2)
        """,
        [sf, sf, username or f"{user_id}@example.com", user_id,
         user_messages, user_messages,
         tool_calls, model, input_tokens, output_tokens,
         cache_read, cache_creation],
    )


# ---------------------------------------------------------------------------
# Sessions tab
# ---------------------------------------------------------------------------


def test_sessions_endpoint_scopes_to_caller(stats_conn, tmp_path, monkeypatch):
    """User A's sessions endpoint must not return user B's rows."""
    # Point session-fs scan at an empty dir so unprocessed-jsonl path is no-op.
    monkeypatch.setenv("AGNES_SESSION_DATA_DIR", str(tmp_path / "noop"))

    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    _seed_user(stats_conn, uid="ub", email="bob@example.com")
    _seed_session(stats_conn, sf="a1.jsonl", user_id="ua",
                  started_sql="current_timestamp - INTERVAL 1 HOUR",
                  user_messages=4, input_tokens=100, output_tokens=50)
    _seed_session(stats_conn, sf="b1.jsonl", user_id="ub",
                  started_sql="current_timestamp - INTERVAL 1 HOUR",
                  user_messages=9, input_tokens=999, output_tokens=999)

    from app.api.me_stats import list_self_sessions
    res_a = list_self_sessions(
        limit=50, offset=0,
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    assert res_a["total"] == 1
    assert res_a["rows"][0]["session_file"] == "a1.jsonl"
    assert res_a["rows"][0]["user_messages"] == 4
    assert res_a["rows"][0]["tokens_total"] == 150


def test_sessions_endpoint_pagination(stats_conn, tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_SESSION_DATA_DIR", str(tmp_path / "noop"))
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    for i in range(5):
        _seed_session(stats_conn, sf=f"s{i}.jsonl", user_id="ua",
                      started_sql=f"current_timestamp - INTERVAL {i} HOUR",
                      user_messages=i)

    from app.api.me_stats import list_self_sessions
    page1 = list_self_sessions(
        limit=2, offset=0,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    page2 = list_self_sessions(
        limit=2, offset=2,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    assert page1["total"] == 5
    assert len(page1["rows"]) == 2
    assert len(page2["rows"]) == 2
    assert page1["rows"][0]["session_file"] != page2["rows"][0]["session_file"]


# ---------------------------------------------------------------------------
# Tokens tab
# ---------------------------------------------------------------------------


def test_pending_upload_started_at_is_utc_aware(stats_conn, monkeypatch, tmp_path):
    """An unprocessed upload's ``started_at`` is its mtime as an aware UTC
    instant, not a naive local time: the ``days`` window compares against a
    UTC boundary, and a naive value read back as UTC shifted the instant by
    the server's offset (Devin Review on #2756)."""
    import os
    from datetime import UTC, datetime as _dt

    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    base = tmp_path / "sessions"
    (base / "ua").mkdir(parents=True)
    f = base / "ua" / "pending.jsonl"
    f.write_text("{}\n")
    stamp = _dt(2026, 9, 20, 22, 30, tzinfo=UTC).timestamp()
    os.utime(f, (stamp, stamp))
    monkeypatch.setenv("AGNES_SESSION_DATA_DIR", str(base))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))

    from app.api.me_stats import list_self_sessions
    res = list_self_sessions(
        limit=50, offset=0,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    (row,) = [r for r in res["rows"] if r["session_file"] == "pending.jsonl"]
    assert row["processed"] is False
    parsed = _dt.fromisoformat(row["started_at"])
    assert parsed.tzinfo is not None
    assert parsed == _dt(2026, 9, 20, 22, 30, tzinfo=UTC)

    # A window that opens AFTER the file's UTC instant excludes it; one that
    # opens before includes it — on any server timezone.
    from app.services import activity_summary
    monkeypatch.setattr(activity_summary, "period_start", lambda d: _dt(2026, 9, 21, tzinfo=UTC))
    res_after = list_self_sessions(
        limit=50, offset=0, days=7,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    assert all(r["session_file"] != "pending.jsonl" for r in res_after["rows"])


def test_tokens_endpoint_empty_user(stats_conn):
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    from app.api.me_stats import get_tokens
    res = get_tokens(
        response=Response(),
        days=30,
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    assert res["totals"]["total"] == 0
    assert res["daily"] == []
    assert res["by_model"] == []
    assert res["top_sessions"] == []


def test_tokens_endpoint_aggregates(stats_conn):
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    _seed_session(stats_conn, sf="x.jsonl", user_id="ua",
                  started_sql="current_timestamp - INTERVAL 1 HOUR",
                  model="claude-opus-4-7",
                  input_tokens=100, output_tokens=50,
                  cache_read=800, cache_creation=25)
    _seed_session(stats_conn, sf="y.jsonl", user_id="ua",
                  started_sql="current_timestamp - INTERVAL 2 DAY",
                  model="claude-sonnet-4-6",
                  input_tokens=200, output_tokens=100,
                  cache_read=400, cache_creation=10)
    # Far-past row: outside the `days=7` window, so it is in NONE of the
    # blocks — totals, by_model, top sessions and the daily series all
    # answer for the same period (Devin Review on #2756: a lifetime total
    # under a period label contradicted the chart beside it).
    _seed_session(stats_conn, sf="z.jsonl", user_id="ua",
                  started_sql="current_timestamp - INTERVAL 60 DAY",
                  model="claude-opus-4-7",
                  input_tokens=1, output_tokens=1)

    from app.api.me_stats import get_tokens
    res = get_tokens(
        response=Response(),
        days=7,
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    # Period totals: the two in-window sessions only
    assert res["totals"]["sessions"] == 2
    assert res["totals"]["input"] == 300
    assert res["totals"]["output"] == 150
    assert res["totals"]["cache_read"] == 1200
    assert res["totals"]["cache_creation"] == 35
    assert res["totals"]["total"] == 1685

    # Daily series window excludes the 60-day-old row
    daily_sessions = sum(d["sessions"] for d in res["daily"])
    assert daily_sessions == 2

    # By-model: opus has 1 in-window session (x), sonnet has 1 (y)
    models = {m["model"]: m for m in res["by_model"]}
    assert models["claude-opus-4-7"]["sessions"] == 1
    assert models["claude-sonnet-4-6"]["sessions"] == 1

    # Top sessions: largest first, and only the in-window ones
    assert {s["session_file"] for s in res["top_sessions"]} == {"x.jsonl", "y.jsonl"}
    assert res["top_sessions"][0]["total"] >= res["top_sessions"][1]["total"]

    # A session in the first hour of the window's FIRST calendar day is in
    # every block too — the token reads open at the same 00:00 UTC boundary
    # the strip and the record use, not at a rolling `now - 7 days`.
    from app.services.usage_stats import period_start
    first_hour = (period_start(7) + __import__("datetime").timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    _seed_session(stats_conn, sf="w.jsonl", user_id="ua",
                  started_sql=f"TIMESTAMP '{first_hour}'",
                  model="claude-sonnet-4-6",
                  input_tokens=10, output_tokens=0)
    from app.services.activity_summary import drop_user_activity_cache
    drop_user_activity_cache("ua")
    res_edge = get_tokens(
        response=Response(),
        days=7,
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    assert res_edge["totals"]["sessions"] == 3
    assert res_edge["totals"]["input"] == 310
    assert "w.jsonl" in {s["session_file"] for s in res_edge["top_sessions"]}
    assert sum(d["sessions"] for d in res_edge["daily"]) == 3

    # The wide window brings the old row back everywhere.
    res_all = get_tokens(
        response=Response(),
        days=365,
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    assert res_all["totals"]["sessions"] == 4
    assert res_all["totals"]["total"] == 1697
    assert {s["session_file"] for s in res_all["top_sessions"]} == {"x.jsonl", "y.jsonl", "z.jsonl", "w.jsonl"}


# ---------------------------------------------------------------------------
# Data access tab
# ---------------------------------------------------------------------------


def test_queries_endpoint_filters_to_query_actions(stats_conn):
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    repo = AuditRepository(stats_conn)
    repo.log(user_id="ua", action="query.local", resource="orders",
             result="ok", duration_ms=42)
    repo.log(user_id="ua", action="query.remote", resource="web_sessions",
             result="ok", duration_ms=1500)
    # Non-query action — must not appear
    repo.log(user_id="ua", action="manifest.fetch", result="ok")
    # Same query action but different user — must not appear
    repo.log(user_id="ub", action="query.local", result="ok")

    from app.api.me_stats import list_self_queries
    res = list_self_queries(
        limit=50, cursor_ts=None, cursor_id=None,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    assert len(res["rows"]) == 2
    actions = {r["action"] for r in res["rows"]}
    assert actions == {"query.local", "query.remote"}


# ---------------------------------------------------------------------------
# Sync activity tab
# ---------------------------------------------------------------------------


def test_sync_endpoint_returns_manifest_fetch_rows(stats_conn):
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    repo = AuditRepository(stats_conn)
    repo.log(user_id="ua", action="manifest.fetch", resource="manifest",
             result="ok", client_kind="api")
    repo.log(user_id="ua", action="sync.trigger", result="ok")
    # `agnes push` delivering a session — the "pushed sessions" half of the view.
    repo.log(user_id="ua", action="session.upload", resource="s1.jsonl", result="ok")
    # Other user — must not leak
    repo.log(user_id="ub", action="manifest.fetch", result="ok")
    # Unrelated action — must not surface
    repo.log(user_id="ua", action="query.local", result="ok")
    # Stamp last_pull_at so the header card has a value
    stats_conn.execute(
        "UPDATE users SET last_pull_at = current_timestamp WHERE id = ?",
        ["ua"],
    )

    from app.api.me_stats import list_self_sync_activity
    res = list_self_sync_activity(
        limit=50, cursor_ts=None, cursor_id=None,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    actions = {r["action"] for r in res["rows"]}
    assert actions == {"manifest.fetch", "sync.trigger", "session.upload"}
    assert res["last_pull_at"] is not None


def test_sync_endpoint_is_not_crowded_out_by_other_users(stats_conn):
    """The read is filtered on the caller in the repository, not on a newest-
    N workspace-wide page in Python: sixty rows of someone else's syncs must
    not push the caller's own single row off a 50-row page (Devin Review on
    #2756)."""
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    repo = AuditRepository(stats_conn)
    repo.log(user_id="ua", action="sync.trigger", result="ok")
    for _ in range(60):
        repo.log(user_id="ub", action="manifest.fetch", result="ok")

    from app.api.me_stats import list_self_sync_activity
    res = list_self_sync_activity(
        limit=50, cursor_ts=None, cursor_id=None,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    assert [r["action"] for r in res["rows"]] == ["sync.trigger"]
    assert res["next_cursor"] is None


def test_sync_endpoint_days_window_drops_old_rows(stats_conn):
    _seed_user(stats_conn, uid="ua", email="alice@example.com")
    repo = AuditRepository(stats_conn)
    repo.log(user_id="ua", action="sync.trigger", result="ok")
    stats_conn.execute(
        "UPDATE audit_log SET timestamp = current_timestamp - INTERVAL 40 DAY WHERE user_id = 'ua'"
    )
    repo.log(user_id="ua", action="manifest.fetch", result="ok")

    from app.api.me_stats import list_self_sync_activity
    res = list_self_sync_activity(
        limit=50, cursor_ts=None, cursor_id=None, days=7,
        user={"id": "ua", "email": "alice@example.com"}, conn=stats_conn,
    )
    assert [r["action"] for r in res["rows"]] == ["manifest.fetch"]


# ---------------------------------------------------------------------------
# Manifest endpoint writes the audit_log row
# ---------------------------------------------------------------------------


def test_sync_manifest_writes_audit_row(stats_conn, monkeypatch, tmp_path):
    """GET /api/sync/manifest must emit a manifest.fetch audit_log row
    so the Sync activity tab can list per-pull history."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    _seed_user(stats_conn, uid="ua", email="alice@example.com")

    from app.api.sync import sync_manifest
    sync_manifest(
        user={"id": "ua", "email": "alice@example.com"},
        conn=stats_conn,
    )
    rows = stats_conn.execute(
        "SELECT action, resource, result, client_kind FROM audit_log "
        "WHERE user_id = ? ORDER BY timestamp DESC",
        ["ua"],
    ).fetchall()
    assert len(rows) == 1
    action, resource, result, client_kind = rows[0]
    assert action == "manifest.fetch"
    assert resource == "manifest"
    assert result == "success"
    assert client_kind == "api"
