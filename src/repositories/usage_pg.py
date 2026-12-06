"""Postgres-backed usage repository.

Mirrors ``src/repositories/usage.py``. ``INSERT OR IGNORE`` becomes
``ON CONFLICT DO NOTHING``; ``INSERT OR REPLACE`` becomes
``ON CONFLICT (...) DO UPDATE SET ...``.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Generator, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine

from services.session_processors.usage_lib import (
    _MARKETPLACE_30D_TRACKER,
    _MARKETPLACE_ATTRIBUTION_TRACKER,
    MARKETPLACE_ATTRIBUTION_VERSION,
    WINDOW_30D_REFRESH_SECONDS,
    _aggregate_events,
)
from src.brain_testing.visibility import visible_sql, with_run
from src.db_pg import bounded_statements, exceeded_statement_bound
from src.marketplace_item_index import BareNameIndex, load_bare_name_index
from src.repositories.session_facets_pg import category_filter_sql
from src.repositories.session_taxonomy_pg import not_private_sql
from src.repositories.usage import (
    _ACTIVE_FROM_TOKEN_GROUPS,
    _ACTIVITY_BY_DAY,
    _ACTIVITY_ROLLUP,
    _ACTIVITY_STRIP,
    _HOME_SESSIONS,
    _TOKEN_GROUPS,
    _activity_days,
    _activity_params,
    _activity_rows,
    _configured_bq_data_project,
    _home_stats,
    _merge_frequency,
    _merge_top_tables,
    _registry_identity_keys,
    _session_day_rows,
    _sessions_series,
    _slow_actions_from_raw,
    _token_group_rows,
    _top_skill_row,
    _until_end,
)
from src.repositories.usage_turns_pg import _TOKEN_COLUMNS, TURN_DAY_AGGREGATES

logger = logging.getLogger(__name__)

_EXPORT_FETCH_ROWS = 5000
_STORED_SINCE = datetime(2000, 1, 1, tzinfo=UTC)
_STORED_DAYS_AHEAD = 730
_ROLLUP_STREAM_OPTIONS = {"stream_results": True, "yield_per": 5000}

_EVENT_COLS = [
    "id",
    "session_id",
    "session_file",
    "username",
    "event_uuid",
    "parent_uuid",
    "event_type",
    "tool_name",
    "skill_name",
    "subagent_type",
    "command_name",
    "is_error",
    "source",
    "ref_id",
    "model",
    "cwd",
    "occurred_at",
    "processor_version",
    "user_id",
]

# Group-by buckets for /telemetry/query — PG dialect.
# 'day' pins AT TIME ZONE 'UTC': occurred_at is timestamptz, and a bare
# CAST(ts AS DATE) buckets in the session TimeZone — day labels would drift
# on a non-UTC server. DuckDB needs no pin (session TZ pinned to UTC in
# src/duckdb_conn.py).
_GROUP_BY_COLUMNS = {
    "day": ("CAST((occurred_at AT TIME ZONE 'UTC') AS DATE)", "day"),
    "username": ("username", "username"),
    "tool_name": ("tool_name", "tool_name"),
    "source": ("source", "source"),
    "ref_id": ("ref_id", "ref_id"),
}

# Any surface reporting "tool calls" to a user means ALL agent-initiated
# calls — native tool_use + MCP tools + subagent dispatches — matching
# `tool_errors`, which counts `is_error` across every kind. (Slash commands
# are user-typed, not tool calls.)
#
# WHICH expression gives that total depends on who wrote the row.
# `compute_summary` counted `tool_calls` as native-only until commit
# 2f1ee29e8 (2026-08-31) widened it to `TOOL_EVENT_TYPES = {tool_use,
# mcp_call, subagent}` and bumped USAGE_PROCESSOR_VERSION to 10 — but a SECOND branch bumped
# 9 -> 10 at the same time for an unrelated change, and the merge that
# reconciled them (f1dad00e5, "one version bump for two v10s") landed the
# widened definition at 11. So v10 rows exist with EITHER meaning, and only
# v11+ is guaranteed inclusive. Calling
# the other two columns "breakdowns of it, not siblings". Adding all three
# was right before that bump and double-counts every MCP and subagent call
# after it — inflating the denominator of the tool-error rate, the one
# direction that makes a failing instance look healthier than it is.
#
# A version bump re-processes every session whose file still exists, so
# almost every row is v10+; a row whose file was removed before that pass
# can still be sitting at v9 with the old meaning. Reading the version is
# what makes both of them right, and costs one CASE.
_CALLS_NATIVE_ONLY_BELOW = 11
_CALLS_SUM = (
    f"CASE WHEN COALESCE(processor_version, 0) >= {_CALLS_NATIVE_ONLY_BELOW} "
    "THEN COALESCE(tool_calls, 0) "
    "ELSE COALESCE(tool_calls, 0) + COALESCE(mcp_calls, 0) + COALESCE(subagent_dispatches, 0) END"
)

#: Every token a session was charged for, in one expression. Sortable, unlike
#: the USD cost derived from it: pricing is model-aware and lives in
#: `src/llm_pricing.py`, and restating that price table in SQL to sort on it
#: would be a second definition of what a token costs. Mirrors the DuckDB
#: sibling.
_TOKENS_SUM = (
    "COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) "
    "+ COALESCE(cache_read_tokens, 0) + COALESCE(cache_creation_tokens, 0)"
)


def _long_prompt_counts(values: Sequence) -> dict[str, int]:
    return {key: int(value or 0) for key, value in zip(_TOKEN_COLUMNS, values, strict=True)}


#: The export's SIGNATURE: an exported web-chat session is named after the
#: id its own turns carry (`app/chat/session_export.py`), so basename ==
#: `chat-<session_id>.jsonl` identifies a file this instance generated. The
#: bare `chat-` prefix is a naming convention, not provenance — the upload
#: API accepts any safe filename. Same test `services/session_processors/
#: facets.py` uses to decide which driver owns a file. Mirrors the DuckDB
#: sibling.
_CHAT_FILE_PREDICATE = "regexp_replace(session_file, '^.*/', '') = 'chat-' || session_id || '.jsonl'"
_TURN_KEY = f"CASE WHEN {_CHAT_FILE_PREDICATE} THEN regexp_replace(session_file, '^.*/', '') ELSE session_file END"

_SESSION_SORT_KEYS = {
    "started_at": "started_at",
    "uploaded_at": "uploaded_at",
    "ended_at": "ended_at",
    "tool_calls": f"({_CALLS_SUM})",
    "tool_errors": "tool_errors",
    "active_seconds": "active_seconds",
    "username": "username",
    "primary_model": "primary_model",
    "total_tokens": f"({_TOKENS_SUM})",
}

_SESSION_COLS = [
    "session_file",
    "session_id",
    "username",
    "started_at",
    "ended_at",
    "uploaded_at",
    "active_seconds",
    "wall_seconds",
    "user_messages",
    "assistant_messages",
    "tool_calls",
    "tool_errors",
    "skill_invocations",
    "subagent_dispatches",
    "mcp_calls",
    "slash_commands",
    "distinct_tools",
    "distinct_skills",
    "primary_model",
    # v44 token counters — stored since the processor learned to sum
    # message.usage, but never projected until TCRD-222 (mirrors the
    # DuckDB sibling).
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "origin",
]


_SUMMARY_UPSERT_SQL = """
    INSERT INTO usage_session_summary
        (session_file, session_id, username, started_at, ended_at,
         active_seconds, wall_seconds, user_messages, assistant_messages,
         tool_calls, tool_errors, skill_invocations, subagent_dispatches,
         mcp_calls, slash_commands, distinct_tools, distinct_skills,
         primary_model, input_tokens, output_tokens, cache_read_tokens,
         cache_creation_tokens, processor_version, user_id,
         uploaded_at, origin, claude_account)
    VALUES (:sf, :sid, :u, :sa, :ea,
            :acts, :walls, :um, :am,
            :tc, :te, :si, :sd,
            :mc, :sc, :dt, :ds,
            :pm, :it, :ot, :crt,
            :cct, :pv, :uid,
            COALESCE(:upat, CURRENT_TIMESTAMP), :origin, :claude_account)
    ON CONFLICT (session_file) DO UPDATE SET
      session_id           = EXCLUDED.session_id,
      username             = EXCLUDED.username,
      started_at           = EXCLUDED.started_at,
      ended_at             = EXCLUDED.ended_at,
      active_seconds       = EXCLUDED.active_seconds,
      wall_seconds         = EXCLUDED.wall_seconds,
      user_messages        = EXCLUDED.user_messages,
      assistant_messages   = EXCLUDED.assistant_messages,
      tool_calls           = EXCLUDED.tool_calls,
      tool_errors          = EXCLUDED.tool_errors,
      skill_invocations    = EXCLUDED.skill_invocations,
      subagent_dispatches  = EXCLUDED.subagent_dispatches,
      mcp_calls            = EXCLUDED.mcp_calls,
      slash_commands       = EXCLUDED.slash_commands,
      distinct_tools       = EXCLUDED.distinct_tools,
      distinct_skills      = EXCLUDED.distinct_skills,
      primary_model        = EXCLUDED.primary_model,
      input_tokens         = EXCLUDED.input_tokens,
      output_tokens        = EXCLUDED.output_tokens,
      cache_read_tokens    = EXCLUDED.cache_read_tokens,
      cache_creation_tokens= EXCLUDED.cache_creation_tokens,
      processor_version    = EXCLUDED.processor_version,
      user_id              = EXCLUDED.user_id,
      uploaded_at = COALESCE(usage_session_summary.uploaded_at, EXCLUDED.uploaded_at),
      origin = COALESCE(EXCLUDED.origin, usage_session_summary.origin),
      claude_account = CASE WHEN :claude_account_known THEN EXCLUDED.claude_account
                            ELSE COALESCE(EXCLUDED.claude_account, usage_session_summary.claude_account) END
"""


def _summary_params(summary: dict, processor_version: int) -> dict:
    return {
        "sf": summary["session_file"],
        "sid": summary.get("session_id", ""),
        "u": summary.get("username"),
        "sa": summary.get("started_at"),
        "ea": summary.get("ended_at"),
        "acts": summary.get("active_seconds", 0),
        "walls": summary.get("wall_seconds", 0),
        "um": summary.get("user_messages", 0),
        "am": summary.get("assistant_messages", 0),
        "tc": summary.get("tool_calls", 0),
        "te": summary.get("tool_errors", 0),
        "si": summary.get("skill_invocations", 0),
        "sd": summary.get("subagent_dispatches", 0),
        "mc": summary.get("mcp_calls", 0),
        "sc": summary.get("slash_commands", 0),
        "dt": summary.get("distinct_tools", 0),
        "ds": summary.get("distinct_skills", 0),
        "pm": summary.get("primary_model"),
        "it": summary.get("input_tokens", 0),
        "ot": summary.get("output_tokens", 0),
        "crt": summary.get("cache_read_tokens", 0),
        "cct": summary.get("cache_creation_tokens", 0),
        "pv": processor_version,
        "uid": summary.get("user_id"),
        "upat": summary.get("uploaded_at"),
        "origin": summary.get("origin"),
        "claude_account": summary.get("claude_account"),
        "claude_account_known": "claude_account" in summary,
    }


_EVENT_STATEMENT_ROWS = 1000
_EVENT_DELETE_ROWS = 200_000
_REATTRIBUTE_ROWS = 1000
_EVENTS_TABLE = sa.table("usage_events", *(sa.column(c) for c in _EVENT_COLS))


def _insert_events(conn: sa.Connection, rows: list[dict], processor_version: int) -> None:
    if not rows:
        return
    params = []
    for r in rows:
        row = {c: r.get(c) for c in _EVENT_COLS}
        if row.get("is_error") is None:
            row["is_error"] = False
        row["processor_version"] = processor_version
        params.append(row)
    for start in range(0, len(params), _EVENT_STATEMENT_ROWS):
        batch = params[start : start + _EVENT_STATEMENT_ROWS]
        conn.execute(pg_insert(_EVENTS_TABLE).values(batch).on_conflict_do_nothing(index_elements=["id"]))


_TELEMETRY_KPIS_SQL = """SELECT SUM(n) FILTER (WHERE by_tool = 0),
       COUNT(username) FILTER (WHERE by_tool = 0),
       COUNT(tool_name) FILTER (WHERE by_tool = 1),
       SUM(errors) FILTER (WHERE by_tool = 0)
FROM (SELECT GROUPING(username) AS by_tool, username, tool_name, COUNT(*) AS n,
             COUNT(*) FILTER (WHERE is_error) AS errors
      FROM usage_events WHERE {where}
      GROUP BY GROUPING SETS ((username), (tool_name))) grouped"""


_ORGANIZATION_SQL = "nullif(lower(btrim(c.organization_id)), '')"


class UsagePgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    # ------------------------------------------------------------------
    # telemetry aggregate reads (Postgres).  Mirrors UsageRepository.
    # ------------------------------------------------------------------

    @staticmethod
    def _events_where(filters: dict) -> tuple[str, dict]:
        where = ["occurred_at >= :since"]
        params: dict = {"since": filters["since"]}
        if filters.get("username"):
            where.append("username = :username")
            params["username"] = filters["username"]
        if filters.get("tool_name"):
            where.append("tool_name = :tool_name")
            params["tool_name"] = filters["tool_name"]
        if filters.get("source"):
            where.append("source = :source")
            params["source"] = filters["source"]
        if filters.get("event_type"):
            where.append("event_type = :event_type")
            params["event_type"] = filters["event_type"]
        if filters.get("only_errors"):
            where.append("is_error = TRUE")
        if filters.get("q"):
            where.append("(tool_name LIKE :q OR skill_name LIKE :q OR subagent_type LIKE :q OR command_name LIKE :q)")
            params["q"] = f"%{filters['q']}%"
        return " AND ".join(where), params

    def summary_top_tools(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT tool_name, source, COUNT(*) AS n
                       FROM usage_events
                       WHERE occurred_at >= :cutoff AND tool_name IS NOT NULL
                       GROUP BY tool_name, source ORDER BY n DESC LIMIT :lim"""
                ),
                {"cutoff": cutoff, "lim": limit},
            ).fetchall()
        return [{"tool_name": r[0], "source": r[1], "invocations": int(r[2])} for r in rows]

    def summary_top_users(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT username, COUNT(*) AS n FROM usage_events
                       WHERE occurred_at >= :cutoff
                       GROUP BY username ORDER BY n DESC LIMIT :lim"""
                ),
                {"cutoff": cutoff, "lim": limit},
            ).fetchall()
        return [{"username": r[0], "tool_calls": int(r[1])} for r in rows]

    def summary_error_rate(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT tool_name, COUNT(*) AS n,
                              SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS err
                       FROM usage_events
                       WHERE occurred_at >= :cutoff AND tool_name IS NOT NULL
                       GROUP BY tool_name HAVING COUNT(*) > 0
                       ORDER BY n DESC LIMIT :lim"""
                ),
                {"cutoff": cutoff, "lim": limit},
            ).fetchall()
        return [
            {
                "tool_name": r[0],
                "invocations": int(r[1]),
                "errors": int(r[2]),
                "rate": float(r[2]) / float(r[1]) if r[1] else 0.0,
            }
            for r in rows
        ]

    def summary_mcp_clients(self, cutoff: datetime, limit: int = 20) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT params->>'client' AS client,
                              COUNT(*) AS n,
                              COUNT(DISTINCT user_id) AS users,
                              SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END) AS failed
                       FROM audit_log
                       WHERE timestamp >= :cutoff AND action = 'mcp.tool_call'
                       GROUP BY params->>'client' ORDER BY n DESC, client LIMIT :lim"""
                ),
                {"cutoff": cutoff, "lim": limit},
            ).fetchall()
        return [
            {"client": r[0] or None, "tool_calls": int(r[1]), "users": int(r[2]), "failed": int(r[3] or 0)}
            for r in rows
        ]

    def summary_dau(self, start_date: date) -> dict[date, int]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day,
                              COUNT(DISTINCT username) AS n
                       FROM usage_events
                       WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :start
                       GROUP BY day ORDER BY day"""
                ),
                {"start": start_date},
            ).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    _TURN_FALLBACK_ARM = f"""UNION ALL
    SELECT
        w.session,
        t.day,
        t.model,
        t.turns,
        t.placed,
        t.input_tokens,
        t.output_tokens,
        t.cache_read_tokens,
        t.cache_creation_tokens,
        t.long_prompt_input_tokens,
        t.long_prompt_output_tokens,
        t.long_prompt_cache_read_tokens,
        t.long_prompt_cache_creation_tokens,
        t.prompts
    FROM windowed w
    CROSS JOIN LATERAL (
        SELECT model, {TURN_DAY_AGGREGATES}
        FROM usage_turns
        WHERE usage_turns.session_file = w.turn_key
            AND (usage_turns.user_id IS NULL OR usage_turns.user_id = w.user_id)
        GROUP BY 1, 2
    ) t
    WHERE NOT EXISTS (SELECT 1 FROM usage_turn_days r WHERE r.session_file = w.turn_key)
    """

    _ACTIVE_SESSION_DAYS = f"""
        owned AS (
            SELECT
                user_id,
                session_file AS session,
                {_TURN_KEY} AS turn_key,
                started_at,
                ended_at,
                user_messages,
                distinct_tools,
                primary_model,
                COALESCE(input_tokens, 0) AS input_tokens,
                COALESCE(output_tokens, 0) AS output_tokens,
                COALESCE(cache_read_tokens, 0) AS cache_read_tokens,
                COALESCE(cache_creation_tokens, 0) AS cache_creation_tokens,
                {_TOKENS_SUM} AS tokens
            FROM usage_session_summary
            WHERE user_id IS NOT NULL {{user_filter}} {{session_filter}}
        ),
        windowed AS (
            SELECT * FROM owned WHERE GREATEST(started_at, COALESCE(ended_at, started_at)) >= :since {{until_filter}}
        ),
        shared_keys AS (
            SELECT {_TURN_KEY} AS turn_key
            FROM usage_session_summary
            WHERE user_id IS NOT NULL AND (session_file NOT LIKE '%/%' OR session_file LIKE '%/chat-%.jsonl'){{shared_scope}}
            GROUP BY 1
            HAVING COUNT(*) > 1
        ),
        turn_days AS (
            SELECT
                w.session,
                r.day,
                NULLIF(r.model, '') AS model,
                r.turns,
                r.placed,
                r.input_tokens,
                r.output_tokens,
                r.cache_read_tokens,
                r.cache_creation_tokens,
                r.long_prompt_input_tokens,
                r.long_prompt_output_tokens,
                r.long_prompt_cache_read_tokens,
                r.long_prompt_cache_creation_tokens,
                r.prompts
            FROM windowed w
            JOIN usage_turn_days r ON r.session_file = w.turn_key AND (r.user_id IS NULL OR r.user_id = w.user_id)
            {{turn_fallback}}
        ),
        turn_totals AS (
            SELECT
                session,
                SUM(turns) AS turns,
                SUM(placed) AS placed,
                SUM(input_tokens) AS input_tokens,
                SUM(output_tokens) AS output_tokens,
                SUM(cache_read_tokens) AS cache_read_tokens,
                SUM(cache_creation_tokens) AS cache_creation_tokens,
                BOOL_AND(prompts IS NOT NULL) AS prompts_known
            FROM turn_days
            GROUP BY session
        ),
        summaries AS (
            SELECT
                w.*,
                CAST((w.started_at AT TIME ZONE 'UTC') AS DATE) AS start_day,
                GREATEST(
                    CAST((w.started_at AT TIME ZONE 'UTC') AS DATE),
                    LEAST(
                        CAST((GREATEST(w.started_at, COALESCE(w.ended_at, w.started_at)) AT TIME ZONE 'UTC') AS DATE),
                        CAST(:until AS DATE)
                    )
                ) AS end_day,
                w.started_at >= :since AS in_window,
                COALESCE(
                    k.turn_key IS NULL
                    AND tt.placed = tt.turns
                    AND tt.input_tokens = w.input_tokens
                    AND tt.output_tokens = w.output_tokens
                    AND tt.cache_read_tokens = w.cache_read_tokens
                    AND tt.cache_creation_tokens = w.cache_creation_tokens,
                    FALSE
                ) AS has_turns,
                COALESCE(tt.prompts_known, FALSE) AS prompts_known
            FROM windowed w
            LEFT JOIN turn_totals tt ON tt.session = w.session
            LEFT JOIN shared_keys k ON k.turn_key = w.turn_key
        ),
        token_groups AS (
            SELECT
                s.user_id,
                s.session,
                d.day,
                d.model,
                'turn' AS basis,
                d.turns,
                d.input_tokens,
                d.output_tokens,
                d.cache_read_tokens,
                d.cache_creation_tokens,
                d.long_prompt_input_tokens,
                d.long_prompt_output_tokens,
                d.long_prompt_cache_read_tokens,
                d.long_prompt_cache_creation_tokens,
                CASE WHEN s.prompts_known THEN d.prompts ELSE 0 END AS prompts
            FROM turn_days d
            JOIN summaries s ON s.session = d.session AND s.has_turns
            WHERE d.day >= CAST(:since_day AS DATE) AND d.day <= CAST(:until AS DATE)
            UNION ALL
            SELECT
                s.user_id,
                s.session,
                d.day,
                CASE WHEN d.priced THEN s.primary_model END,
                CASE WHEN d.priced THEN 'session' ELSE 'span' END,
                NULL,
                CASE WHEN d.priced THEN s.input_tokens ELSE 0 END,
                CASE WHEN d.priced THEN s.output_tokens ELSE 0 END,
                CASE WHEN d.priced THEN s.cache_read_tokens ELSE 0 END,
                CASE WHEN d.priced THEN s.cache_creation_tokens ELSE 0 END,
                0,
                0,
                0,
                0,
                CASE WHEN d.priced THEN s.user_messages ELSE 0 END
            FROM summaries s
            CROSS JOIN LATERAL (
                SELECT CAST(g AS DATE) AS day, CAST(g AS DATE) = s.start_day AND s.in_window AS priced
                FROM unnest(ARRAY(SELECT generate_series(
                    CAST(GREATEST(s.start_day, CAST(:since_day AS DATE)) AS TIMESTAMP),
                    CAST(s.end_day AS TIMESTAMP),
                    INTERVAL '1 day'
                ))) AS g
            ) d
            WHERE NOT s.has_turns
            UNION ALL
            SELECT
                s.user_id, s.session, s.start_day, NULL, 'prompt', NULL, 0, 0, 0, 0, 0, 0, 0, 0, s.user_messages
            FROM summaries s
            WHERE s.has_turns AND NOT s.prompts_known AND s.in_window AND s.user_messages > 0
        ),
        {{active}},
        active_sessions AS (
            SELECT DISTINCT user_id, session FROM active WHERE counted
        )
    """

    def _turn_rollup_complete(self) -> bool:
        from src.repositories.usage_turns_pg import UsageTurnsPgRepository

        return UsageTurnsPgRepository(self._engine).turn_rollup_complete()

    def _active_session_days(
        self,
        since: datetime,
        user_id: str | None = None,
        *,
        user_ids: Sequence[str] | None = None,
        until: date | None = None,
        session_files: Sequence[str] | None = None,
        unbounded: bool = False,
    ) -> tuple[str, dict]:
        params = _activity_params(since, user_id, until)
        if unbounded:
            params["since_day"] = _STORED_SINCE.date()
            params["since"] = _STORED_SINCE
            params["until"] = datetime.now(UTC).date() + timedelta(days=_STORED_DAYS_AHEAD)
        if user_ids is not None:
            params["user_ids"] = list(user_ids)
            user_filter = "AND user_id = ANY(CAST(:user_ids AS text[]))"
        else:
            user_filter = "" if user_id is None else "AND user_id = :user_id"
        until_filter = "" if until is None else "AND started_at < :until_end"
        session_filter = ""
        if session_files is not None:
            params["session_files"] = list(session_files)
            session_filter = "AND session_file = ANY(CAST(:session_files AS text[]))"
        shared_scope = (
            ""
            if user_id is None and user_ids is None and session_files is None
            else " AND (session_file = ANY(ARRAY(SELECT turn_key FROM windowed WHERE turn_key LIKE 'chat-%.jsonl'))"
            " OR session_id = ANY(ARRAY(SELECT substring(turn_key FROM '^chat-(.*)[.]jsonl$') FROM windowed"
            " WHERE turn_key LIKE 'chat-%.jsonl')))"
        )
        turn_fallback = "" if self._turn_rollup_complete() else self._TURN_FALLBACK_ARM
        ctes = self._ACTIVE_SESSION_DAYS.format(
            user_filter=user_filter,
            until_filter=until_filter,
            session_filter=session_filter,
            shared_scope=shared_scope,
            turn_fallback=turn_fallback,
            active=_ACTIVE_FROM_TOKEN_GROUPS,
        )
        return ctes, params

    def _activity_read(self, sql: str, params: dict) -> Sequence:
        with self._engine.begin() as conn:
            conn.execute(sa.text("SET LOCAL jit = off"))
            return conn.execute(sa.text(sql), params).fetchall()

    def activity_token_groups(
        self, since: datetime, user_ids: Sequence[str] | None = None, until: date | None = None
    ) -> list[dict]:
        if user_ids is not None and not user_ids:
            return []
        ctes, params = self._active_session_days(since, user_ids=user_ids, until=until)
        return _token_group_rows(self._activity_read(f"WITH {ctes} {_TOKEN_GROUPS}", params))

    def summary_active_days_by_user(self, since: datetime, user_id: str | None = None) -> list[dict]:
        """Mirrors ``UsageRepository.summary_active_days_by_user``, except that
        a session with turn rows in ``usage_turns`` counts on each day it has a
        turn in the window and contributes the tokens of those turns, so a
        session that started before the window still counts for what it did
        inside it. A summary's turns are the ones filed under its ``turn_key``
        and are used only when they account for exactly the summary's tokens
        (the rule ``_priced_contributions_sql`` prices by); a summary whose
        turns do not (not yet backfilled, partly recorded, a shared key) falls
        back to the DuckDB rule, and turns of a session with no summary do
        not count."""
        ctes, params = self._active_session_days(since, user_id)
        return _activity_rows(self._activity_read(f"WITH {ctes}, {_ACTIVITY_ROLLUP}", params))

    def summary_activity_by_day(self, user_id: str | None, since: datetime) -> list[dict]:
        """Mirrors ``UsageRepository.summary_activity_by_day`` with the turn
        days of :meth:`summary_active_days_by_user`."""
        ctes, params = self._active_session_days(since, user_id)
        return _activity_days(self._activity_read(f"WITH {ctes} {_ACTIVITY_BY_DAY}", params))

    def claude_account_split(self, user_id: str, since: datetime) -> tuple[dict[str, int], int | None]:
        ctes, params = self._active_session_days(since, user_id)
        rows = self._activity_read(
            f"WITH {ctes}, mine AS MATERIALIZED (SELECT s.claude_account, {_ORGANIZATION_SQL} AS organization "
            "FROM active_sessions a JOIN usage_session_summary s ON s.session_file = a.session "
            "LEFT JOIN client_sessions c ON c.legacy_key = a.session) "
            "SELECT claude_account, count(*), (SELECT count(DISTINCT organization) FROM mine) "
            "FROM mine GROUP BY claude_account",
            params,
        )
        kinds = {account or "unknown": int(count) for account, count, _ in rows}
        organizations = int(rows[0][2]) if rows and rows[0][2] else None
        return kinds, organizations

    def shared_claude_organization_counts(self, since: datetime, user_ids: Sequence[str]) -> dict[str, int]:
        from src.repositories.session_taxonomy_pg import not_held_sql

        if not user_ids:
            return {}
        ctes, params = self._active_session_days(since, user_ids=user_ids)
        rows = self._activity_read(
            f"WITH {ctes} SELECT a.user_id, count(DISTINCT {_ORGANIZATION_SQL}) "
            "FROM active_sessions a "
            "JOIN client_sessions c ON c.legacy_key = a.session "
            "CROSS JOIN LATERAL (SELECT CAST('analyst' AS text) AS source, c.client_session_id AS thread_id) t "
            f"WHERE {not_held_sql('t')} GROUP BY a.user_id",
            params,
        )
        return {user_id: int(count) for user_id, count in rows if count}

    def summary_activity_strip(self, user_id: str, since: datetime) -> tuple[list[dict], list[dict]]:
        ctes, params = self._active_session_days(since, user_id)
        rows = self._activity_read(f"WITH {ctes}, {_ACTIVITY_STRIP}", params)
        return (
            _activity_rows([r[1:8] for r in rows if r[0] == "total"]),
            _activity_days([r[8:] for r in rows if r[0] == "day"]),
        )

    def summary_slow_actions(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        # PG has no approx_quantile; pull raw durations and reuse the shared
        # Python percentile helper so DuckDB and PG return identical shapes.
        with self._engine.connect() as conn:
            raw = conn.execute(
                sa.text(
                    """SELECT action, duration_ms FROM audit_log
                       WHERE timestamp >= :cutoff
                         AND duration_ms IS NOT NULL AND duration_ms > 0"""
                ),
                {"cutoff": cutoff},
            ).fetchall()
        return _slow_actions_from_raw([(r[0], r[1]) for r in raw], limit)

    def summary_query_telemetry(self, cutoff: datetime, limit: int = 10) -> dict:
        """On-demand aggregation over the query-telemetry audit rows (#410).

        PG mirror of UsageRepository.summary_query_telemetry — same output
        shape. ``resource`` is ``table:<id>`` or ``table:<id>:as:<snapshot>``;
        ``scan_bytes`` comes from the JSONB ``params->>'bytes_scanned'``.
        Like the DuckDB sibling, recorded paths are folded onto the registry id
        that owns them (``registered``) by the shared
        ``_registry_identity_keys`` / ``_merge_*`` helpers, split by outcome
        (``failed``), and ranked by successful queries.
        """
        # ``table:<id>[:as:<name>]`` → <id>: strip the 6-char "table:" prefix,
        # then cut any ":as:" suffix. PG substring is 1-indexed (from 7).
        # lower(): registry ids are lowercased at registration, and rows
        # written before the parser lowercased its output can carry mixed
        # case — fold both so a table is one row and the registry join
        # is not a byte comparison (Devin Review on #1121).
        table_id_expr = "lower(split_part(substring(resource from 7), ':as:', 1))"
        # JSONB text extraction → numeric. NULLIF guards empty strings.
        bytes_expr = "NULLIF(params->>'bytes_scanned', '')::bigint"
        # `result` is 'success' or an 'error.<code>' string; NULL on rows
        # written before the column existed, which count as neither.
        failed_expr = "SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END)"

        with self._engine.connect() as conn:
            # Every spelling a registered table can appear under in query SQL,
            # oldest-registered-first (see the DuckDB sibling).
            registry_rows = conn.execute(
                sa.text(
                    """SELECT id, name, source_type, bucket, source_table, bq_fqn
                       FROM table_registry
                       ORDER BY registered_at, id"""
                )
            ).fetchall()
            # Grouped by the recorded path; the fold onto registry ids and the
            # ranking happen after, so the LIMIT cannot be pushed into SQL.
            top_rows = conn.execute(
                sa.text(
                    f"""SELECT {table_id_expr} AS table_id,
                               COUNT(*) AS queries,
                               {failed_expr} AS failed,
                               COALESCE(SUM({bytes_expr}), 0) AS scan_bytes,
                               SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                               SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                        FROM audit_log
                        WHERE timestamp >= :cutoff
                          AND action IN ('query.remote', 'query.local', 'snapshot.create')
                          AND resource LIKE 'table:%'
                        GROUP BY {table_id_expr}"""
                ),
                {"cutoff": cutoff},
            ).fetchall()
            freq_rows = conn.execute(
                sa.text(
                    f"""SELECT CAST((timestamp AT TIME ZONE 'UTC') AS DATE) AS day,
                               {table_id_expr} AS table_id,
                               SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                               SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                        FROM audit_log
                        WHERE timestamp >= :cutoff
                          AND action IN ('query.remote', 'query.local')
                          AND resource LIKE 'table:%'
                        GROUP BY day, {table_id_expr}
                        ORDER BY day DESC,
                                 (SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END)
                                  + SUM(CASE WHEN action = 'query.local' THEN 1 ELSE 0 END)) DESC"""
                ),
                {"cutoff": cutoff},
            ).fetchall()
            totals = conn.execute(
                sa.text(
                    f"""SELECT COALESCE(SUM({bytes_expr}), 0) AS total_scan_bytes,
                               SUM(CASE WHEN action = 'query.remote'    THEN 1 ELSE 0 END) AS remote,
                               SUM(CASE WHEN action = 'query.local'     THEN 1 ELSE 0 END) AS local,
                               SUM(CASE WHEN action = 'snapshot.create' THEN 1 ELSE 0 END) AS snaps
                        FROM audit_log
                        WHERE timestamp >= :cutoff
                          AND action IN ('query.remote', 'query.local', 'snapshot.create')"""
                ),
                {"cutoff": cutoff},
            ).fetchone()

        identity_keys = _registry_identity_keys(
            [
                {
                    "id": r[0],
                    "name": r[1],
                    "source_type": r[2],
                    "bucket": r[3],
                    "source_table": r[4],
                    "bq_fqn": r[5],
                }
                for r in registry_rows
            ],
            _configured_bq_data_project(),
        )
        top_tables = _merge_top_tables(top_rows, identity_keys, limit)
        frequency = _merge_frequency(freq_rows, identity_keys)
        return {
            "top_tables": top_tables,
            "frequency": frequency,
            "total_scan_bytes": int(totals[0] or 0),
            "remote_queries": int(totals[1] or 0),
            "local_queries": int(totals[2] or 0),
            "snapshot_creates": int(totals[3] or 0),
        }

    def table_usage_ranking(self, *, since: datetime, until: datetime, user_id: str | None = None) -> list[dict]:
        table_id_expr = "lower(split_part(substring(resource from 7), ':as:', 1))"
        failed_expr = "SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END)"
        where = (
            "timestamp >= :since AND timestamp < :until "
            "AND action IN ('query.remote', 'query.local') AND resource LIKE 'table:%'"
        )
        params: dict = {"since": since, "until": until}
        if user_id is not None:
            where += " AND user_id = :user_id"
            params["user_id"] = user_id
        with self._engine.connect() as conn:
            registry_rows = conn.execute(
                sa.text(
                    """SELECT id, name, source_type, bucket, source_table, bq_fqn
                       FROM table_registry
                       ORDER BY registered_at, id"""
                )
            ).fetchall()
            rows = conn.execute(
                sa.text(
                    f"""SELECT {table_id_expr} AS table_id,
                               COUNT(*) AS queries,
                               {failed_expr} AS failed,
                               0 AS scan_bytes,
                               SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                               SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                        FROM audit_log
                        WHERE {where}
                        GROUP BY {table_id_expr}"""
                ),
                params,
            ).fetchall()
        identity_keys = _registry_identity_keys(
            [
                {"id": r[0], "name": r[1], "source_type": r[2], "bucket": r[3], "source_table": r[4], "bq_fqn": r[5]}
                for r in registry_rows
            ],
            _configured_bq_data_project(),
        )
        return _merge_top_tables([tuple(r) for r in rows], identity_keys, 0)

    def telemetry_facets(self, since: datetime) -> dict:
        def _facet(col: str, lim: int) -> list:
            with self._engine.connect() as conn:
                rows = conn.execute(
                    sa.text(
                        f"SELECT {col}, COUNT(*) AS n FROM usage_events "
                        f"WHERE occurred_at >= :since AND {col} IS NOT NULL "
                        f"GROUP BY {col} ORDER BY n DESC LIMIT :lim"
                    ),
                    {"since": since, "lim": lim},
                ).fetchall()
            return [{"value": r[0], "count": r[1]} for r in rows]

        return {
            "users": _facet("username", 50),
            "tools": _facet("tool_name", 50),
            "sources": _facet("source", 20),
            "event_types": _facet("event_type", 20),
        }

    def telemetry_kpis(self, filters: dict) -> dict:
        where_sql, params = self._events_where(filters)
        with self._engine.connect() as conn:
            row = conn.execute(sa.text(_TELEMETRY_KPIS_SQL.format(where=where_sql)), params).fetchone()
        total, users, tools, errors = (int(x or 0) for x in row)
        return {"events_total": total, "distinct_users": users, "distinct_tools": tools, "errors": errors}

    def usage_query(
        self,
        filters: dict,
        *,
        group_by: str | None,
        sort_col: str,
        sort_dir: str,
        limit: int,
        offset: int,
    ) -> dict:
        """Filtered + optionally grouped read against usage_events (PG).

        ``group_by`` ∈ {None, 'day', 'username', 'tool_name', 'source', 'ref_id'}.
        Mirrors ``UsageRepository.usage_query`` with named :params for PG.
        """
        where_sql, params = self._events_where(filters)
        sort_dir = "ASC" if sort_dir.upper() == "ASC" else "DESC"

        if group_by and group_by in _GROUP_BY_COLUMNS:
            expr, alias = _GROUP_BY_COLUMNS[group_by]
            valid_sort = {
                "bucket": expr,
                "invocations": "COUNT(*)",
                "distinct_users": "COUNT(DISTINCT username)",
                "distinct_sessions": "COUNT(DISTINCT session_id)",
                "errors": "SUM(CASE WHEN is_error THEN 1 ELSE 0 END)",
            }
            order_expr = valid_sort.get(sort_col, "COUNT(*)")
            with self._engine.connect() as conn:
                total_buckets = int(
                    conn.execute(
                        sa.text(f"SELECT COUNT(DISTINCT {expr}) FROM usage_events WHERE {where_sql}"),
                        params,
                    ).scalar()
                    or 0
                )
                rows = conn.execute(
                    sa.text(
                        f"""SELECT {expr} AS bucket,
                                   COUNT(*) AS invocations,
                                   COUNT(DISTINCT username) AS distinct_users,
                                   COUNT(DISTINCT session_id) AS distinct_sessions,
                                   SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                            FROM usage_events WHERE {where_sql}
                            GROUP BY {expr}
                            ORDER BY {order_expr} {sort_dir}
                            LIMIT :lim OFFSET :off"""
                    ),
                    dict(params, lim=limit, off=offset),
                ).fetchall()
            out = [
                {
                    "bucket": (str(r[0]) if r[0] is not None else None),
                    "invocations": int(r[1] or 0),
                    "distinct_users": int(r[2] or 0),
                    "distinct_sessions": int(r[3] or 0),
                    "errors": int(r[4] or 0),
                }
                for r in rows
            ]
            return {
                "group_by": group_by,
                "group_alias": alias,
                "rows": out,
                "total": total_buckets,
                "limit": limit,
                "offset": offset,
                "next_offset": offset + limit if (offset + limit) < total_buckets else None,
            }

        # ungrouped — raw events
        _COLS = [
            "id",
            "occurred_at",
            "username",
            "source",
            "ref_id",
            "event_type",
            "tool_name",
            "skill_name",
            "subagent_type",
            "command_name",
            "is_error",
            "session_id",
            "model",
        ]
        valid_sort_raw = {"occurred_at": "occurred_at", "invocations": "occurred_at"}
        order_expr = valid_sort_raw.get(sort_col, "occurred_at")
        with self._engine.connect() as conn:
            total = int(
                conn.execute(
                    sa.text(f"SELECT COUNT(*) FROM usage_events WHERE {where_sql}"),
                    params,
                ).scalar()
                or 0
            )
            rows = conn.execute(
                sa.text(
                    f"""SELECT {",".join(_COLS)}
                       FROM usage_events WHERE {where_sql}
                       ORDER BY {order_expr} {sort_dir}
                       LIMIT :lim OFFSET :off"""
                ),
                dict(params, lim=limit, off=offset),
            ).fetchall()
        out = []
        for r in rows:
            d = dict(zip(_COLS, r))
            if d.get("occurred_at"):
                d["occurred_at"] = d["occurred_at"].isoformat()
            out.append(d)
        return {
            "group_by": None,
            "rows": out,
            "total": total,
            "limit": limit,
            "offset": offset,
            "next_offset": offset + limit if (offset + limit) < total else None,
        }

    # ------------------------------------------------------------------
    # admin telemetry export + text-to-SQL execution (Postgres).
    # Mirrors UsageRepository.
    # ------------------------------------------------------------------

    @staticmethod
    def _export_where(filters: dict) -> tuple[str, dict]:
        """Compose the WHERE clause for the admin export (named :params).

        Unlike ``_events_where`` every key is optional:
          since (datetime), until (datetime), username, source.
        """
        where, params = ["1=1"], {}
        if filters.get("since") is not None:
            where.append("occurred_at >= :since")
            params["since"] = filters["since"]
        if filters.get("until") is not None:
            where.append("occurred_at < :until")
            params["until"] = filters["until"]
        if filters.get("username"):
            where.append("username = :username")
            params["username"] = filters["username"]
        if filters.get("source"):
            where.append("source = :source")
            params["source"] = filters["source"]
        return " AND ".join(where), params

    def export_events(self, filters: dict, *, timeout_ms: int) -> tuple[list[str], Generator[tuple]]:
        stream = self._stream_export_events(filters, timeout_ms)
        return next(stream), stream

    def _stream_export_events(self, filters: dict, timeout_ms: int) -> Generator[Any]:
        where_sql, params = self._export_where(filters)
        statement = sa.text(f"SELECT * FROM usage_events WHERE {where_sql} ORDER BY occurred_at")
        try:
            with self._engine.connect() as conn:
                with bounded_statements(timeout_ms):
                    conn.begin()
                    result = conn.execute(statement, params, execution_options={"stream_results": True})
                    batch = result.fetchmany(_EXPORT_FETCH_ROWS)
                yield list(result.keys())
                while batch:
                    for row in batch:
                        yield tuple(row)
                    batch = result.fetchmany(_EXPORT_FETCH_ROWS)
        except Exception as exc:
            if exceeded_statement_bound(exc):
                raise TimeoutError(f"export exceeded {timeout_ms} ms") from exc
            raise

    def execute_readonly_select(self, sql: str, *, max_rows: int, timeout_ms: int) -> tuple[list[str], list[tuple]]:
        """Execute a caller-validated SELECT (usage.ask) on this backend.

        The caller MUST pass the statement through
        ``src.usage_ask.validate_select_only`` first — this method adds no
        validation of its own. Returns ``(columns, rows)``.
        """
        try:
            with bounded_statements(timeout_ms), self._engine.connect() as conn, conn.begin():
                conn.exec_driver_sql("SET TRANSACTION READ ONLY")
                cursor = conn.connection.driver_connection.cursor(name="usage_ask")
                try:
                    cursor.execute(sql, None)
                    cols = [column.name for column in cursor.description]
                    rows = [tuple(r) for r in cursor.fetchmany(max_rows)]
                finally:
                    cursor.close()
        except Exception as exc:
            if exceeded_statement_bound(exc):
                raise TimeoutError(f"query exceeded {timeout_ms} ms") from exc
            raise
        return cols, rows

    # ------------------------------------------------------------------
    # /home status frame (Postgres).  Mirrors UsageRepository.home_stats.
    # ------------------------------------------------------------------

    def home_stats(self, user_id: str, username: str, since: datetime) -> dict:
        ctes, params = self._active_session_days(since, user_id)
        rows = self._activity_read(
            f"""
            WITH {ctes},
            home_rows AS (
                SELECT
                    session, basis, prompts, input_tokens, output_tokens, cache_read_tokens,
                    cache_creation_tokens
                FROM token_groups
                WHERE basis <> 'turn' OR day > CAST(:since_day AS DATE)
                UNION ALL
                SELECT
                    s.session,
                    'turn',
                    CASE WHEN s.prompts_known THEN u.prompts ELSE 0 END,
                    u.input_tokens,
                    u.output_tokens,
                    u.cache_read_tokens,
                    u.cache_creation_tokens
                FROM summaries s
                JOIN usage_turns u
                    ON u.session_file = s.turn_key AND (u.user_id IS NULL OR u.user_id = s.user_id)
                WHERE s.has_turns
                    AND u.occurred_at >= :since
                    AND CAST((u.occurred_at AT TIME ZONE 'UTC') AS DATE) = CAST(:since_day AS DATE)
            ),
            {_HOME_SESSIONS}
            SELECT
                h.session, cs.folder, h.counted, h.prompts, h.input_tokens, h.output_tokens,
                h.cache_read_tokens, h.cache_creation_tokens
            FROM home_sessions h
            LEFT JOIN client_sessions cs ON cs.legacy_key = h.session
            """,
            params,
        )
        with self._engine.connect() as conn:
            cwds = conn.execute(
                sa.text(
                    """
                    SELECT DISTINCT session_file, cwd FROM usage_events
                    WHERE (user_id = :uid OR username = :uname)
                      AND cwd IS NOT NULL
                      AND occurred_at >= :since
                    """
                ),
                {"uid": user_id, "uname": username, "since": since},
            ).fetchall()
        return _home_stats(rows, cwds)

    # ------------------------------------------------------------------
    # session summary aggregate reads (Postgres).
    # ------------------------------------------------------------------

    @staticmethod
    def _anchor_col(anchor: str | None) -> str:
        """Anchor mirror of the DuckDB sibling (browser default: uploaded).

        Shared by `_sessions_where` and `sessions_facets`: a facet windowed
        on a different anchor than the listing it filters can omit a value
        whose rows are on screen.
        """
        return "COALESCE(uploaded_at, started_at)" if anchor == "uploaded" else "started_at"

    @staticmethod
    def _sessions_where(filters: dict) -> tuple[str, dict]:
        anchor_col = UsagePgRepository._anchor_col(filters.get("anchor"))
        where = [f"{anchor_col} >= :since"]
        params: dict = {"since": filters["since"]}
        # A closed window, when the caller asks for one. The KPI endpoint
        # makes four separate reads — totals, the series, the percentiles,
        # the failing tools — and each opens its own connection, so a
        # session arriving between them landed in the later reads only and
        # the trend stopped summing to the headline above it. Pinning the
        # upper edge once per request makes all four describe the same
        # interval without a shared transaction.
        if filters.get("until") is not None:
            where.append(f"{anchor_col} <= :until")
            params["until"] = filters["until"]
        if filters.get("username"):
            where.append("username = :username")
            params["username"] = filters["username"]
        if filters.get("model"):
            where.append("primary_model = :model")
            params["model"] = filters["model"]
        if filters.get("only_errors"):
            where.append("tool_errors > 0")
        if filters.get("q"):
            where.append("(session_id LIKE :q OR session_file LIKE :q)")
            params["q"] = f"%{filters['q']}%"
        # A verdict filter is a JOIN, not a pre-resolved id list.
        #
        # It was a list once: ask `session_facets` for the matching thread
        # ids, then `session_id IN (...)`. Three things were wrong with that,
        # all of them invisible until someone hit them. The ids lost their
        # CORPUS, and a facet's identity is `(source, thread_id)` precisely
        # because a chat id and an analyst id may coincide — one verdict then
        # selected both sessions. The facet pre-window had to guess a time
        # column, and `conversation_start` is not the arrival clock the
        # listing defaults to, so a month-old conversation uploaded today
        # dropped out of its own verdict filter. And the list had to be
        # capped, which refused `?outcome=failed&username=alice` because
        # twenty thousand OTHER people's conversations also failed.
        #
        # An EXISTS against the same database answers all three: the key
        # carries the corpus, the window is the listing's own, and every
        # other filter narrows the same statement. `session_facets` is
        # Postgres-only, which is why this lives here and the DuckDB sibling
        # refuses (the API answers 501 there long before this point).
        outcome = filters.get("outcome")
        facet_category = filters.get("facet_category")
        if outcome or facet_category:
            if outcome == "unknown" and facet_category:
                # "Nobody analyzed it" and "its analyzed category is X" have
                # an empty intersection: the category lives on the facet row
                # whose absence `unknown` asserts.
                where.append("1 = 0")
            else:
                corpus = "CASE WHEN " + _CHAT_FILE_PREDICATE + " THEN 'chat' ELSE 'analyst' END"
                terms = [
                    "f.thread_id = usage_session_summary.session_id",
                    f"f.source = {corpus}",
                ]
                if facet_category:
                    category_sql, category_params = category_filter_sql(
                        facet_category, facet="f", param="facet_category"
                    )
                    terms.append(category_sql)
                    params.update(category_params)
                if outcome in ("succeeded", "failed"):
                    terms.append("f.task_succeeded = :facet_succeeded")
                    params["facet_succeeded"] = outcome == "succeeded"
                terms.append(not_private_sql("f"))
                exists = (
                    f"EXISTS (SELECT 1 FROM session_facets f WHERE {visible_sql('f')} AND "
                    + " AND ".join(terms)
                    + ")"
                )
                params.update(with_run())
                where.append(f"NOT {exists}" if outcome == "unknown" else exists)
        # A human's own reading of the session: tag, review state, thumb.
        # Same shape as the verdict filter above and for the same reasons —
        # a correlated EXISTS inside the one statement that already carries
        # the window, rather than a pre-resolved list of session ids.
        tag = filters.get("tag")
        review = filters.get("review")
        rating = filters.get("rating")
        if tag or review or rating:
            ann = "SELECT 1 FROM session_annotations a WHERE a.session_file = usage_session_summary.session_file"
            if tag:
                # The tags are one JSON array per row; expanding it in the
                # EXISTS keeps the match exact (a `LIKE '%billing%'` would
                # also match `billing-escalation`).
                where.append(
                    f"EXISTS ({ann} AND EXISTS (SELECT 1 FROM json_array_elements_text(a.tags) t "
                    "WHERE t.value = :ann_tag))"
                )
                params["ann_tag"] = tag
            if rating:
                where.append(f"EXISTS ({ann} AND a.rating = :ann_rating)")
                params["ann_rating"] = rating
            if review == "reviewed":
                where.append(f"EXISTS ({ann} AND a.review_state = 'reviewed')")
            elif review == "unreviewed":
                # No annotation at all, or one that says nothing about review
                # — "nobody has said either way", which is not the same as
                # "somebody looked and moved on".
                where.append(f"NOT EXISTS ({ann} AND a.review_state IS NOT NULL)")
            elif review == "needs_review":
                # The QUEUE, and the reason it is not just a stored flag:
                # a conversation the extraction itself flagged (low
                # confidence, self-contradiction, no category, no label) is
                # waiting for a human whether or not anyone has pressed a
                # button on it. What takes it OUT of the queue is a human
                # saying "reviewed" — so the two halves are "somebody asked
                # for a look" and "the machine asked for one and nobody has
                # answered".
                #
                # The flag predicate is compiled from its single definition
                # in `session_facets_pg`, never restated here: the queue and
                # the audit page must not disagree about what "flagged"
                # means.
                from src.repositories.session_facets_pg import any_flag_sql

                corpus = "CASE WHEN " + _CHAT_FILE_PREDICATE + " THEN 'chat' ELSE 'analyst' END"
                flagged = (
                    f"EXISTS (SELECT 1 FROM session_facets WHERE {visible_sql('session_facets')} AND "
                    "session_facets.thread_id = usage_session_summary.session_id AND "
                    f"session_facets.source = {corpus} AND ({any_flag_sql()}) "
                    f"AND {not_private_sql('session_facets')})"
                )
                signed_off = f"EXISTS ({ann} AND a.review_state = 'reviewed')"
                asked_for = f"EXISTS ({ann} AND a.review_state = 'needs_review')"
                where.append(f"({asked_for} OR ({flagged} AND NOT {signed_off}))")
                params.update(with_run())
        if filters.get("identity_id"):
            where.append(
                "EXISTS (SELECT 1 FROM client_sessions c WHERE c.legacy_key = usage_session_summary.session_file "
                "AND c.identity_id = :identity_id)"
            )
            params["identity_id"] = filters["identity_id"]
        source = filters.get("source")
        if source == "chat":
            where.append(f"({_CHAT_FILE_PREDICATE})")
        elif source == "cli":
            where.append(f"NOT ({_CHAT_FILE_PREDICATE})")
        elif source == "upload":
            where.append(f"NOT ({_CHAT_FILE_PREDICATE}) AND origin IS NULL")
        elif source == "telemetry":
            where.append("origin IS NOT NULL")
        return " AND ".join(where), params

    def sessions_count(self, filters: dict) -> int:
        where_sql, params = self._sessions_where(filters)
        with self._engine.connect() as conn:
            v = conn.execute(
                sa.text(f"SELECT COUNT(*) FROM usage_session_summary WHERE {where_sql}"),
                params,
            ).scalar()
        return int(v or 0)

    def sessions_list(self, filters: dict, *, sort_col: str, direction: str, limit: int, offset: int) -> list[dict]:
        return self.sessions_page(filters, sort_col=sort_col, direction=direction, limit=limit, offset=offset)[0]

    def sessions_page(
        self,
        filters: dict,
        *,
        sort_col: str,
        direction: str,
        limit: int,
        offset: int = 0,
        after: tuple | None = None,
    ) -> tuple[list[dict], tuple | None]:
        where_sql, params = self._sessions_where(filters)
        col = _SESSION_SORT_KEYS.get(sort_col, "started_at")
        direction = "ASC" if direction.upper() == "ASC" else "DESC"
        if after is None:
            fetched = self._session_rows(
                where_sql,
                params,
                col=col,
                order=f"{col} {direction} NULLS LAST, session_file",
                limit=limit + 1,
                offset=offset,
            )
        else:
            value, last_file = after
            cmp = "<" if direction == "DESC" else ">"
            keyed = dict(params, after_value=value, after_file=last_file)
            fetched = []
            if value is not None:
                fetched = self._session_rows(
                    f"{where_sql} AND {col} {cmp}= :after_value"
                    f" AND ({col} {cmp} :after_value OR session_file > :after_file)",
                    keyed,
                    col=col,
                    order=f"{col} {direction}, session_file",
                    limit=limit + 1,
                )
            if len(fetched) <= limit:
                tail = " AND session_file > :after_file" if value is None else ""
                fetched += self._session_rows(
                    f"{where_sql} AND {col} IS NULL{tail}",
                    keyed,
                    col=col,
                    order="session_file",
                    limit=limit + 1 - len(fetched),
                )
        page = fetched[:limit]
        next_key = (page[-1][1], page[-1][0]["session_file"]) if len(fetched) > limit else None
        return [row for row, _ in page], next_key

    def _session_rows(
        self, where_sql: str, params: dict, *, col: str, order: str, limit: int, offset: int = 0
    ) -> list[tuple[dict, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT {",".join(_SESSION_COLS)}, ({_CALLS_SUM}) AS tool_calls_total, {col} AS sort_value
                       FROM usage_session_summary WHERE {where_sql}
                       ORDER BY {order}
                       LIMIT :lim OFFSET :off"""
                ),
                dict(params, lim=limit, off=offset),
            ).fetchall()
        # `tool_calls_total` rides along as a DERIVED column: which columns
        # add up to "all tool calls" depends on the row's processor version
        # (see `_CALLS_SUM`), and that is not a rule three clients should
        # each re-derive from a projection that does not even carry the
        # version.
        return [(dict(zip([*_SESSION_COLS, "tool_calls_total"], r[:-1], strict=True)), r[-1]) for r in rows]

    def sessions_kpis(self, filters: dict) -> dict:
        where_sql, params = self._sessions_where(filters)
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"""SELECT COUNT(*),
                              COUNT(DISTINCT username),
                              SUM(CASE WHEN tool_errors > 0 THEN 1 ELSE 0 END),
                              SUM({_CALLS_SUM}),
                              SUM(tool_errors)
                       FROM usage_session_summary WHERE {where_sql}"""
                ),
                params,
            ).fetchone()
        sessions_total, users, error_sessions, tool_calls_total, tool_errors_total = (int(x or 0) for x in row)
        return {
            "sessions_total": sessions_total,
            "distinct_users": users,
            "error_sessions": error_sessions,
            "tool_calls_total": tool_calls_total,
            "tool_errors_total": tool_errors_total,
        }

    def sessions_token_totals_by_model(self, filters: dict) -> list[dict]:
        """Mirror of ``UsageRepository.sessions_token_totals_by_model`` — the
        window's token counters GROUPED BY model, so the caller prices each
        model's usage at its own rate instead of charging a pooled total at
        whichever one it picked. Each group also carries ``sessions`` and
        ``measured_sessions`` so the caller can tell a cheap window from an
        unrecorded one."""
        where_sql, params = self._sessions_where(filters)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT primary_model,
                              SUM(COALESCE(input_tokens, 0)),
                              SUM(COALESCE(output_tokens, 0)),
                              SUM(COALESCE(cache_read_tokens, 0)),
                              SUM(COALESCE(cache_creation_tokens, 0)),
                              COUNT(*),
                              SUM(CASE WHEN ({_TOKENS_SUM}) > 0 THEN 1 ELSE 0 END)
                       FROM usage_session_summary WHERE {where_sql}
                       GROUP BY primary_model"""
                ),
                params,
            ).fetchall()
        return [
            {
                "model": r[0],
                "input_tokens": int(r[1] or 0),
                "output_tokens": int(r[2] or 0),
                "cache_read_tokens": int(r[3] or 0),
                "cache_creation_tokens": int(r[4] or 0),
                "sessions": int(r[5] or 0),
                "measured_sessions": int(r[6] or 0),
            }
            for r in rows
        ]

    #: Mirrors the DuckDB sibling's accepted bucket units.
    _BUCKET_UNITS = ("hour", "day", "week")

    def sessions_bucketed_series(self, filters: dict, *, unit: str = "day") -> list[dict]:
        """Mirror of ``UsageRepository.sessions_bucketed_series`` — the
        window's sessions per period, grouped by period AND model so the
        caller can price each group on its own rate card.

        Truncated in UTC explicitly. `date_trunc` reads the SESSION time
        zone, so on a deployment whose Postgres runs in Europe/Prague a
        "day" bucket started at 23:00 UTC while the window it belongs to
        was computed in UTC — the first and last buckets of every window
        silently held the wrong sessions, and the two backends disagreed
        with each other.
        """
        if unit not in self._BUCKET_UNITS:
            raise ValueError(f"unit must be one of {self._BUCKET_UNITS}, got {unit!r}")
        where_sql, params = self._sessions_where(filters)
        anchor_col = self._anchor_col(filters.get("anchor"))
        bucket_expr = f"date_trunc('{unit}', ({anchor_col}) AT TIME ZONE 'UTC')"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT {bucket_expr} AS bucket,
                              primary_model,
                              COUNT(*),
                              SUM({_CALLS_SUM}),
                              SUM(COALESCE(tool_errors, 0)),
                              SUM(COALESCE(input_tokens, 0)),
                              SUM(COALESCE(output_tokens, 0)),
                              SUM(COALESCE(cache_read_tokens, 0)),
                              SUM(COALESCE(cache_creation_tokens, 0)),
                              SUM(CASE WHEN ({_TOKENS_SUM}) > 0 THEN 1 ELSE 0 END)
                       FROM usage_session_summary WHERE {where_sql}
                       GROUP BY 1, 2 ORDER BY 1"""
                ),
                params,
            ).fetchall()
        return [
            {
                "bucket": r[0],
                "model": r[1],
                "sessions": int(r[2] or 0),
                "tool_calls": int(r[3] or 0),
                "tool_errors": int(r[4] or 0),
                "input_tokens": int(r[5] or 0),
                "output_tokens": int(r[6] or 0),
                "cache_read_tokens": int(r[7] or 0),
                "cache_creation_tokens": int(r[8] or 0),
                # How many of this bucket's sessions have token counters at
                # all. A bucket of unprocessed sessions prices to $0, which
                # is a measurement the data does not support — the caller
                # draws a gap instead (see `_trend_points`).
                "measured_sessions": int(r[9] or 0),
            }
            for r in rows
        ]

    def _priced_contributions_sql(self, where_sql: str, bucket_expr: str) -> str:
        return f"""WITH s AS (
                SELECT session_file,
                       primary_model,
                       {bucket_expr} AS bucket,
                       {_TURN_KEY} AS turn_key,
                       COALESCE(input_tokens, 0) AS i,
                       COALESCE(output_tokens, 0) AS o,
                       COALESCE(cache_read_tokens, 0) AS cr,
                       COALESCE(cache_creation_tokens, 0) AS cc
                FROM usage_session_summary WHERE {where_sql}
            ),
            t AS (
                SELECT session_file AS turn_key,
                       model,
                       SUM(COALESCE(input_tokens, 0)) AS i,
                       SUM(COALESCE(output_tokens, 0)) AS o,
                       SUM(COALESCE(cache_read_tokens, 0)) AS cr,
                       SUM(COALESCE(cache_creation_tokens, 0)) AS cc,
                       SUM(CASE WHEN long_prompt THEN input_tokens ELSE 0 END) AS li,
                       SUM(CASE WHEN long_prompt THEN output_tokens ELSE 0 END) AS lo,
                       SUM(CASE WHEN long_prompt THEN cache_read_tokens ELSE 0 END) AS lcr,
                       SUM(CASE WHEN long_prompt THEN cache_creation_tokens ELSE 0 END) AS lcc
                FROM usage_turns
                WHERE session_file IN (SELECT turn_key FROM s)
                GROUP BY session_file, model
            ),
            tt AS (
                SELECT turn_key, SUM(i) AS i, SUM(o) AS o, SUM(cr) AS cr, SUM(cc) AS cc
                FROM t GROUP BY turn_key
            ),
            dup AS (
                SELECT turn_key FROM (
                    SELECT {_TURN_KEY} AS turn_key
                    FROM usage_session_summary
                ) a
                WHERE turn_key IN (SELECT turn_key FROM s)
                GROUP BY turn_key HAVING COUNT(*) > 1
            ),
            ok AS (
                SELECT s.session_file, s.turn_key
                FROM s JOIN tt ON tt.turn_key = s.turn_key
                WHERE tt.i = s.i AND tt.o = s.o AND tt.cr = s.cr AND tt.cc = s.cc
                  AND s.i + s.o + s.cr + s.cc > 0
                  AND s.turn_key NOT IN (SELECT turn_key FROM dup)
            ),
            g AS (
                SELECT s.session_file, s.bucket, t.model, 'per_model' AS basis,
                       t.i, t.o, t.cr, t.cc, t.li, t.lo, t.lcr, t.lcc
                FROM ok
                JOIN s ON s.session_file = ok.session_file
                JOIN t ON t.turn_key = ok.turn_key
                WHERE t.i + t.o + t.cr + t.cc > 0
                UNION ALL
                SELECT s.session_file, s.bucket, s.primary_model, 'primary_model' AS basis,
                       s.i, s.o, s.cr, s.cc, 0, 0, 0, 0
                FROM s
                WHERE s.session_file NOT IN (SELECT session_file FROM ok)
            )"""

    def sessions_priced_token_groups(self, filters: dict, *, unit: str | None = None) -> list[dict]:
        if unit is not None and unit not in self._BUCKET_UNITS:
            raise ValueError(f"unit must be one of {self._BUCKET_UNITS}, got {unit!r}")
        where_sql, params = self._sessions_where(filters)
        if unit is None:
            bucket_expr = "CAST(NULL AS timestamp)"
        else:
            anchor_col = self._anchor_col(filters.get("anchor"))
            bucket_expr = f"date_trunc('{unit}', ({anchor_col}) AT TIME ZONE 'UTC')"
        cte = self._priced_contributions_sql(where_sql, bucket_expr)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""{cte}
                        SELECT bucket, model, basis,
                               SUM(i), SUM(o), SUM(cr), SUM(cc),
                               COUNT(DISTINCT CASE WHEN i + o + cr + cc > 0 THEN session_file END),
                               SUM(li), SUM(lo), SUM(lcr), SUM(lcc)
                        FROM g
                        GROUP BY bucket, model, basis
                        ORDER BY bucket, model, basis"""
                ),
                params,
            ).fetchall()
        return [
            {
                "bucket": r[0],
                "model": r[1],
                "basis": r[2],
                "input_tokens": int(r[3] or 0),
                "output_tokens": int(r[4] or 0),
                "cache_read_tokens": int(r[5] or 0),
                "cache_creation_tokens": int(r[6] or 0),
                "measured_sessions": int(r[7] or 0),
                "long_prompt": _long_prompt_counts(r[8:12]),
            }
            for r in rows
        ]

    def sessions_cost_basis_counts(self, filters: dict, unpriced_models: list[str | None]) -> dict:
        where_sql, params = self._sessions_where(filters)
        cte = self._priced_contributions_sql(where_sql, "CAST(NULL AS timestamp)")
        named = [m for m in unpriced_models if m is not None]
        terms = ["model IS NULL"] if None in unpriced_models else []
        if named:
            terms.append("model IN :unpriced_models")
        unpriced_sql = " OR ".join(terms) or "FALSE"
        statement = sa.text(
            f"""{cte}
                SELECT COUNT(DISTINCT CASE WHEN basis = 'per_model' THEN session_file END),
                       COUNT(DISTINCT CASE WHEN {unpriced_sql} THEN session_file END)
                FROM g
                WHERE i + o + cr + cc > 0"""
        )
        if named:
            statement = statement.bindparams(sa.bindparam("unpriced_models", expanding=True))
            params = {**params, "unpriced_models": named}
        with self._engine.connect() as conn:
            row = conn.execute(statement, params).one()
        return {"per_model_sessions": int(row[0] or 0), "default_priced_sessions": int(row[1] or 0)}

    def sessions_model_split(self, session_files: list[str]) -> dict[str, list[dict]]:
        if not session_files:
            return {}
        cte = self._priced_contributions_sql("session_file IN :split_files", "CAST(NULL AS timestamp)")
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""{cte}
                        SELECT session_file, model, i, o, cr, cc, li, lo, lcr, lcc
                        FROM g
                        WHERE basis = 'per_model'
                        ORDER BY session_file, i + o + cr + cc DESC, model"""
                ).bindparams(sa.bindparam("split_files", expanding=True)),
                {"split_files": list(session_files)},
            ).fetchall()
        out: dict[str, list[dict]] = {}
        for r in rows:
            out.setdefault(r[0], []).append(
                {
                    "model": r[1],
                    "input_tokens": int(r[2] or 0),
                    "output_tokens": int(r[3] or 0),
                    "cache_read_tokens": int(r[4] or 0),
                    "cache_creation_tokens": int(r[5] or 0),
                    "long_prompt": _long_prompt_counts(r[6:10]),
                }
            )
        return out

    def sessions_duration_percentiles(self, filters: dict) -> dict:
        """Mirror of ``UsageRepository.sessions_duration_percentiles`` —
        ``None`` on an empty window, never 0."""
        where_sql, params = self._sessions_where(filters)
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    f"""SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY active_seconds),
                              PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY active_seconds)
                       FROM usage_session_summary
                       WHERE {where_sql} AND active_seconds IS NOT NULL"""
                ),
                params,
            ).fetchone()
        p50, p95 = (row or (None, None))[:2]
        return {"p50": float(p50) if p50 is not None else None, "p95": float(p95) if p95 is not None else None}

    def sessions_failing_tools(self, filters: dict, *, limit: int = 5) -> list[dict]:
        """Mirror of ``UsageRepository.sessions_failing_tools`` — scoped to
        the filtered sessions by `session_file`, ranked by failures."""
        where_sql, params = self._sessions_where(filters)
        params = dict(params, tool_limit=limit)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT tool_name,
                              COUNT(*) AS invocations,
                              SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                       FROM usage_events
                       WHERE tool_name IS NOT NULL
                         AND session_file IN (
                               SELECT session_file FROM usage_session_summary WHERE {where_sql})
                       GROUP BY tool_name
                       HAVING SUM(CASE WHEN is_error THEN 1 ELSE 0 END) > 0
                       ORDER BY errors DESC, invocations DESC, tool_name
                       LIMIT :tool_limit"""
                ),
                params,
            ).fetchall()
        return [{"tool_name": r[0], "invocations": int(r[1] or 0), "errors": int(r[2] or 0)} for r in rows]

    def session_file_basenames_since(self, since: datetime) -> set[str]:
        """Mirror of ``UsageRepository.session_file_basenames_since``."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT session_file FROM usage_session_summary WHERE COALESCE(uploaded_at, started_at) >= :since"
                ),
                {"since": since},
            ).fetchall()
        return {r[0].rsplit("/", 1)[-1] for r in rows if r[0]}

    def sessions_facets(self, since: datetime, anchor: str | None = "uploaded") -> dict:
        """Distinct usernames + models + surfaces present in
        usage_session_summary for the window, on the SAME anchor as the
        listing these dropdowns filter (default: arrival)."""
        anchor_col = self._anchor_col(anchor)
        with self._engine.connect() as conn:
            users = conn.execute(
                sa.text(
                    "SELECT username, COUNT(*) AS n FROM usage_session_summary "
                    f"WHERE {anchor_col} >= :since AND username IS NOT NULL "
                    "GROUP BY username ORDER BY n DESC"
                ),
                {"since": since},
            ).fetchall()
            models = conn.execute(
                sa.text(
                    "SELECT primary_model, COUNT(*) AS n FROM usage_session_summary "
                    f"WHERE {anchor_col} >= :since AND primary_model IS NOT NULL "
                    "GROUP BY primary_model ORDER BY n DESC"
                ),
                {"since": since},
            ).fetchall()
            sources = conn.execute(
                sa.text(
                    f"SELECT CASE WHEN {_CHAT_FILE_PREDICATE} THEN 'chat' WHEN origin IS NOT NULL "
                    "THEN 'telemetry' ELSE 'upload' END AS src, "
                    "COUNT(*) AS n FROM usage_session_summary "
                    f"WHERE {anchor_col} >= :since GROUP BY 1 ORDER BY n DESC"
                ),
                {"since": since},
            ).fetchall()
        by_source = {r[0]: r[1] for r in sources}
        merged = {"chat": by_source.get("chat", 0), "cli": by_source.get("upload", 0) + by_source.get("telemetry", 0)}
        if by_source.get("telemetry"):
            merged["upload"] = by_source.get("upload", 0)
            merged["telemetry"] = by_source["telemetry"]
        return {
            "users": [{"value": r[0], "count": r[1]} for r in users],
            "models": [{"value": r[0], "count": r[1]} for r in models],
            "sources": [
                {"value": value, "count": count}
                for value, count in sorted(merged.items(), key=lambda kv: -kv[1])
                if count
            ],
        }

    def get_session_summary(self, session_file: str) -> dict | None:
        """Return a summary row dict for a single session_file, or None."""
        _KEYS = (
            "session_id",
            "started_at",
            "ended_at",
            "active_seconds",
            "wall_seconds",
            "user_messages",
            "assistant_messages",
            "tool_calls",
            "tool_errors",
            # Call-kind breakdown: the detail header totals these with
            # tool_calls so "Errors" is never bigger than "Tool calls".
            "mcp_calls",
            "subagent_dispatches",
            "primary_model",
            # TCRD-222 — stored since v44, projected at last.
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_creation_tokens",
            # Resolved users.id (v45) — mirrors the DuckDB sibling: the
            # transcript viewer links into /admin/activity?user_id=….
            "user_id",
        )
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT session_id, started_at, ended_at, active_seconds, wall_seconds, "
                    "user_messages, assistant_messages, tool_calls, tool_errors, "
                    "mcp_calls, subagent_dispatches, "
                    "primary_model, input_tokens, output_tokens, cache_read_tokens, "
                    "cache_creation_tokens, user_id FROM usage_session_summary WHERE session_file = :sf"
                ),
                {"sf": session_file},
            ).fetchone()
        if row is None:
            return None
        return dict(zip(_KEYS, row))

    def list_sessions_for_user_admin(self, *, user_id: str, username: str) -> list[dict]:
        """PG mirror of UsageRepository.list_sessions_for_user_admin (11 cols)."""
        cols = [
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
        ]
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT
                        session_file, session_id, started_at, ended_at,
                        active_seconds, wall_seconds,
                        tool_calls, tool_errors, mcp_calls, subagent_dispatches,
                        primary_model
                    FROM usage_session_summary
                    WHERE user_id = :uid OR username = :uname
                    ORDER BY started_at DESC NULLS LAST
                    """
                ),
                {"uid": user_id, "uname": username},
            ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def list_sessions_for_user_self(self, user_id: str) -> list[dict]:
        """PG mirror of UsageRepository.list_sessions_for_user_self (16 cols).
        Filters on ``user_id``; rows without one (pre-v45) stay out of
        self-views, same as DuckDB."""
        cols = [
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
        ]
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """
                    SELECT
                        session_file, session_id, started_at, ended_at,
                        active_seconds, wall_seconds,
                        user_messages, tool_calls, tool_errors,
                        mcp_calls, subagent_dispatches,
                        input_tokens, output_tokens,
                        cache_read_tokens, cache_creation_tokens,
                        primary_model
                    FROM usage_session_summary
                    WHERE user_id = :uid
                    ORDER BY started_at DESC NULLS LAST
                    """
                ),
                {"uid": user_id},
            ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    # ------------------------------------------------------------------
    # per-user token breakdown reads (Postgres).  Mirrors UsageRepository.
    # Keyed on ``user_id`` (see list_sessions_for_user_self).
    # ------------------------------------------------------------------

    def tokens_top_sessions(self, user_id: str, limit: int = 10, since: datetime | None = None) -> list[dict]:
        where = ["user_id = :uid"]
        params: dict = {"uid": user_id, "lim": limit}
        if since is not None:
            where.append("(started_at >= :since OR ended_at >= :since)")
            params["since"] = since
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""
                    SELECT
                        session_file, session_id, started_at, primary_model,
                        input_tokens, output_tokens,
                        cache_read_tokens, cache_creation_tokens,
                        (COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)
                         + COALESCE(cache_read_tokens, 0) + COALESCE(cache_creation_tokens, 0))
                        AS tokens_total
                    FROM usage_session_summary
                    WHERE {" AND ".join(where)}
                    ORDER BY tokens_total DESC
                    LIMIT :lim
                    """
                ),
                params,
            ).fetchall()
        return [
            {
                "session_file": sf,
                "session_id": sid,
                "started_at": st.isoformat() if hasattr(st, "isoformat") else st,
                "primary_model": pm,
                "input": int(i or 0),
                "output": int(o or 0),
                "cache_read": int(cr or 0),
                "cache_creation": int(cc or 0),
                "total": int(tt or 0),
            }
            for (sf, sid, st, pm, i, o, cr, cc, tt) in rows
        ]

    # ------------------------------------------------------------------
    # adoption dashboard reads (Postgres).  Mirrors UsageRepository.
    # ------------------------------------------------------------------

    _TOKEN_SUM = "input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens"

    # A "real" session excludes the `<synthetic>` processing artifact: synthetic
    # modal model AND no tool calls AND no active time. All three are required —
    # `primary_model` is only the MOST FREQUENT model, so filtering on it alone
    # drops genuine synthetic-dominated sessions that did real work.
    #
    # Adoption KPIs and the digest's session KPI must agree: the digest renders
    # BOTH in one report, and an unexplained gap between two tiles both labelled
    # "Sessions" is exactly the confusion this predicate exists to remove. The
    # sessions BROWSER (`sessions_count` / `sessions_facets`) deliberately does
    # NOT filter — you browse it to inspect artifacts, so they must stay visible.
    #
    # Mirrored in the sibling backend; the copies are pinned equal by a test.
    REAL_SESSION_PREDICATE = """NOT (COALESCE(primary_model, '') = '<synthetic>'
                                  AND COALESCE(tool_calls, 0) = 0
                                  AND COALESCE(active_seconds, 0) = 0)
                                  AND username IS NOT NULL"""

    def adoption_kpis(self, since: datetime) -> dict:
        with self._engine.connect() as conn:
            s = conn.execute(
                sa.text(
                    f"""SELECT COALESCE(SUM(active_seconds), 0),
                               COALESCE(SUM(wall_seconds), 0),
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM(skill_invocations), 0),
                               COALESCE(SUM({self._TOKEN_SUM}), 0),
                               COALESCE(SUM({_CALLS_SUM}), 0),
                               COALESCE(SUM(tool_errors), 0),
                               COUNT(DISTINCT COALESCE(user_id, username))
                          FROM usage_session_summary
                         WHERE started_at >= :since
                           AND {self.REAL_SESSION_PREDICATE}"""
                ),
                {"since": since},
            ).fetchone()
            dskills = conn.execute(
                sa.text(
                    "SELECT COUNT(DISTINCT skill_name) FROM usage_events "
                    "WHERE occurred_at >= :since AND skill_name IS NOT NULL"
                ),
                {"since": since},
            ).scalar()
        return {
            "active_seconds": int(s[0] or 0),
            "wall_seconds": int(s[1] or 0),
            "sessions": int(s[2] or 0),
            "prompts": int(s[3] or 0),
            "skill_invocations": int(s[4] or 0),
            "tokens": int(s[5] or 0),
            "tool_calls": int(s[6] or 0),
            "tool_errors": int(s[7] or 0),
            "active_users": int(s[8] or 0),
            "distinct_skills": int(dskills or 0),
        }

    def adoption_sessions_series(self, start_date: date) -> dict[date, dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT CAST((started_at AT TIME ZONE 'UTC') AS DATE) AS day,
                               COALESCE(SUM(active_seconds), 0),
                               COALESCE(SUM(wall_seconds), 0),
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM({self._TOKEN_SUM}), 0),
                               COALESCE(SUM({_CALLS_SUM}), 0),
                               COALESCE(SUM(user_messages) FILTER (WHERE user_id IS NULL), 0),
                               COALESCE(SUM({self._TOKEN_SUM}) FILTER (WHERE user_id IS NULL), 0)
                          FROM usage_session_summary
                          WHERE CAST((started_at AT TIME ZONE 'UTC') AS DATE) >= :sd
                            AND {self.REAL_SESSION_PREDICATE}
                          GROUP BY day ORDER BY day"""
                ),
                {"sd": start_date},
            ).fetchall()
        return _sessions_series(rows)

    def adoption_events_series(self, start_date: date) -> dict[date, dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day,
                              COUNT(DISTINCT COALESCE(user_id, username)),
                              SUM(CASE WHEN skill_name IS NOT NULL THEN 1 ELSE 0 END)
                         FROM usage_events
                         WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :sd
                         GROUP BY day ORDER BY day"""
                ),
                {"sd": start_date},
            ).fetchall()
        return {r[0]: {"active_users": int(r[1] or 0), "skill_events": int(r[2] or 0)} for r in rows}

    def adoption_top_users(self, since: datetime, limit: int = 10, q: str | None = None) -> list[dict]:
        # adoption stays anchored on started_at (usage-over-time semantics)
        where = ["started_at >= :since", self.REAL_SESSION_PREDICATE]
        params: dict = {"since": since, "lim": limit}
        if q:
            where.append("(username LIKE :q OR user_id LIKE :q)")
            params["q"] = f"%{q}%"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT MAX(user_id), MAX(username),
                               COALESCE(SUM(active_seconds), 0) AS total_active,
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM({self._TOKEN_SUM}), 0),
                               MAX(ended_at)
                          FROM usage_session_summary
                          WHERE {" AND ".join(where)}
                          GROUP BY COALESCE(user_id, username)
                          ORDER BY total_active DESC LIMIT :lim"""
                ),
                params,
            ).fetchall()
        return [
            {
                "user_id": r[0],
                "username": r[1],
                "active_seconds": int(r[2] or 0),
                "sessions": int(r[3] or 0),
                "prompts": int(r[4] or 0),
                "tokens": int(r[5] or 0),
                "last_active": r[6].isoformat() if r[6] else None,
            }
            for r in rows
        ]

    def adoption_session_days(self, since: datetime, until: date) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT MAX(user_id), MAX(username), CAST((started_at AT TIME ZONE 'UTC') AS DATE) AS day,
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM(input_tokens), 0),
                               COALESCE(SUM(output_tokens), 0),
                               COALESCE(SUM(cache_read_tokens), 0),
                               COALESCE(SUM(cache_creation_tokens), 0)
                          FROM usage_session_summary
                          WHERE started_at >= :since AND started_at < :until_end AND {self.REAL_SESSION_PREDICATE}
                          GROUP BY COALESCE(user_id, username), day"""
                ),
                {"since": since, "until_end": _until_end(until)},
            ).fetchall()
        return _session_day_rows(rows)

    def adoption_top_skills(self, since: datetime, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT skill_name, COUNT(*) AS n,
                              COUNT(DISTINCT COALESCE(user_id, username)) AS users
                         FROM usage_events
                         WHERE occurred_at >= :since AND skill_name IS NOT NULL
                         GROUP BY skill_name ORDER BY n DESC LIMIT :lim"""
                ),
                {"since": since, "lim": limit},
            ).fetchall()
        return [{"skill_name": r[0], "invocations": int(r[1]), "distinct_users": int(r[2])} for r in rows]

    def activity_top_skills(self, since: datetime, limit: int = 10, *, min_users: int) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT skill_name, COUNT(*) AS n,
                              COUNT(DISTINCT user_id) AS users,
                              COUNT(DISTINCT CASE WHEN source IN ('curated', 'flea')
                                                  THEN source || ':' || COALESCE(ref_id, '') END),
                              MIN(CASE WHEN source IN ('curated', 'flea') THEN source END),
                              MIN(CASE WHEN source IN ('curated', 'flea') THEN COALESCE(ref_id, '') END)
                         FROM usage_events
                         WHERE occurred_at >= :since AND skill_name IS NOT NULL
                         GROUP BY skill_name
                         HAVING COUNT(DISTINCT user_id) >= :min_users
                         ORDER BY n DESC, skill_name LIMIT :lim"""
                ),
                {"since": since, "min_users": min_users, "lim": limit},
            ).fetchall()
        return [_top_skill_row(r) for r in rows]

    # ── per-user variants ─────────────────────────────────────────────

    _ADOPTION_USER_MATCH = "(user_id = :uid OR (user_id IS NULL AND username = NULLIF(:uname, '')))"

    def adoption_user_kpis(self, since: datetime, user_id: str, username: str) -> dict:
        p = {"since": since, "uid": user_id, "uname": username}
        with self._engine.connect() as conn:
            s = conn.execute(
                sa.text(
                    f"""SELECT COALESCE(SUM(active_seconds), 0),
                               COALESCE(SUM(wall_seconds), 0),
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM({self._TOKEN_SUM}), 0),
                               COALESCE(SUM({_CALLS_SUM}), 0),
                               COALESCE(SUM(tool_errors), 0),
                               MAX(ended_at)
                          FROM usage_session_summary
                          WHERE started_at >= :since
                            AND {self._ADOPTION_USER_MATCH}
                            AND {self.REAL_SESSION_PREDICATE}"""
                ),
                p,
            ).fetchone()
            e = conn.execute(
                sa.text(
                    f"""SELECT COUNT(DISTINCT tool_name),
                              COUNT(DISTINCT skill_name),
                              COUNT(DISTINCT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE))
                         FROM usage_events
                         WHERE occurred_at >= :since
                           AND {self._ADOPTION_USER_MATCH}"""
                ),
                p,
            ).fetchone()
            # The per-user MODEL BREAKDOWN is deliberately NOT filtered: it
            # answers "which models did this user's sessions run on", and
            # `<synthetic>` showing up there is how you diagnose the artifact.
            # Headline KPIs filter; diagnostic breakdowns do not.
            models = conn.execute(
                sa.text(
                    f"""SELECT primary_model, COUNT(*) AS n
                         FROM usage_session_summary
                         WHERE started_at >= :since
                           AND {self._ADOPTION_USER_MATCH}
                           AND primary_model IS NOT NULL
                         GROUP BY primary_model ORDER BY n DESC"""
                ),
                p,
            ).fetchall()
        return {
            "active_seconds": int(s[0] or 0),
            "wall_seconds": int(s[1] or 0),
            "sessions": int(s[2] or 0),
            "prompts": int(s[3] or 0),
            "tokens": int(s[4] or 0),
            "tool_calls": int(s[5] or 0),
            "tool_errors": int(s[6] or 0),
            "last_active": s[7].isoformat() if s[7] else None,
            "distinct_tools": int(e[0] or 0),
            "distinct_skills": int(e[1] or 0),
            "active_days": int(e[2] or 0),
            "models": [{"model": m[0], "count": int(m[1])} for m in models],
        }

    def adoption_user_sessions_series(self, start_date: date, user_id: str, username: str) -> dict[date, dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT CAST((started_at AT TIME ZONE 'UTC') AS DATE) AS day,
                               COALESCE(SUM(active_seconds), 0),
                               COALESCE(SUM(wall_seconds), 0),
                               COUNT(*),
                               COALESCE(SUM(user_messages), 0),
                               COALESCE(SUM({self._TOKEN_SUM}), 0),
                               COALESCE(SUM({_CALLS_SUM}), 0),
                               COALESCE(SUM(user_messages) FILTER (WHERE user_id IS NULL), 0),
                               COALESCE(SUM({self._TOKEN_SUM}) FILTER (WHERE user_id IS NULL), 0)
                          FROM usage_session_summary
                          WHERE CAST((started_at AT TIME ZONE 'UTC') AS DATE) >= :sd
                            AND {self._ADOPTION_USER_MATCH}
                            AND {self.REAL_SESSION_PREDICATE}
                          GROUP BY day ORDER BY day"""
                ),
                {"sd": start_date, "uid": user_id, "uname": username},
            ).fetchall()
        return _sessions_series(rows)

    def adoption_user_events_series(self, start_date: date, user_id: str, username: str) -> dict[date, dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day,
                              SUM(CASE WHEN skill_name IS NOT NULL THEN 1 ELSE 0 END)
                         FROM usage_events
                         WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :sd
                           AND {self._ADOPTION_USER_MATCH}
                         GROUP BY day ORDER BY day"""
                ),
                {"sd": start_date, "uid": user_id, "uname": username},
            ).fetchall()
        return {r[0]: {"skill_events": int(r[1] or 0)} for r in rows}

    def adoption_user_top_skills(self, since: datetime, user_id: str, username: str, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT skill_name, COUNT(*) AS n
                         FROM usage_events
                         WHERE occurred_at >= :since
                           AND {self._ADOPTION_USER_MATCH}
                           AND skill_name IS NOT NULL
                         GROUP BY skill_name ORDER BY n DESC LIMIT :lim"""
                ),
                {"since": since, "uid": user_id, "uname": username, "lim": limit},
            ).fetchall()
        return [{"skill_name": r[0], "invocations": int(r[1])} for r in rows]

    def adoption_user_top_tools(self, since: datetime, user_id: str, username: str, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT tool_name, COUNT(*) AS n FROM (
                           SELECT tool_name FROM usage_events
                            WHERE user_id = :uid AND occurred_at >= :since AND tool_name IS NOT NULL
                           UNION ALL
                           SELECT tool_name FROM usage_events
                            WHERE user_id IS NULL AND username = NULLIF(:uname, '')
                              AND occurred_at >= :since AND tool_name IS NOT NULL
                         ) t
                         GROUP BY tool_name ORDER BY n DESC, tool_name LIMIT :lim"""
                ),
                {"since": since, "uid": user_id, "uname": username, "lim": limit},
            ).fetchall()
        return [{"tool_name": r[0], "invocations": int(r[1])} for r in rows]

    # ------------------------------------------------------------------
    # write methods
    # ------------------------------------------------------------------

    def upsert_events(self, rows: list[dict], *, processor_version: int) -> int:
        if not rows:
            return 0
        with self._engine.begin() as conn:
            _insert_events(conn, rows, processor_version)
        return len(rows)

    def replace_session_events(self, session_file: str, rows: list[dict], *, processor_version: int) -> int:
        with self._engine.begin() as conn:
            return self.replace_events_in(conn, session_file, rows, processor_version=processor_version)

    def reattribute_in(self, conn: sa.Connection, session_file: str, lookup: Any) -> int:
        rows = conn.execute(
            sa.text(
                "SELECT id, skill_name, subagent_type, command_name, source, ref_id FROM usage_events "
                "WHERE session_file = :sf AND (skill_name IS NOT NULL OR subagent_type IS NOT NULL "
                "OR command_name IS NOT NULL OR source <> 'builtin')"
            ),
            {"sf": session_file},
        ).all()
        changed = []
        for row in rows:
            source, parent, _name, _type = lookup.resolve_names(row.skill_name, row.subagent_type, row.command_name)
            ref_id = parent or None
            if (source, ref_id) != (row.source, row.ref_id):
                changed.append({"id": row.id, "source": source, "ref_id": ref_id})
        for start in range(0, len(changed), _REATTRIBUTE_ROWS):
            batch = changed[start : start + _REATTRIBUTE_ROWS]
            conn.execute(
                sa.text(
                    "UPDATE usage_events u SET source = v.source, ref_id = v.ref_id "
                    "FROM unnest(CAST(:ids AS text[]), CAST(:sources AS text[]), CAST(:refs AS text[])) "
                    "AS v(id, source, ref_id) WHERE u.id = v.id"
                ),
                {
                    "ids": [c["id"] for c in batch],
                    "sources": [c["source"] for c in batch],
                    "refs": [c["ref_id"] for c in batch],
                },
            )
        return len(changed)

    def replace_events_in(
        self,
        conn: sa.Connection,
        session_file: str,
        rows: list[dict],
        *,
        processor_version: int,
        since: datetime | None = None,
        event_uuids: Sequence[str] = (),
    ) -> int:
        window = " AND (occurred_at >= :since OR event_uuid = ANY(CAST(:uuids AS text[])))" if since else ""
        conn.execute(
            sa.text("DELETE FROM usage_events WHERE session_file = :sf" + window),
            {"sf": session_file, "since": since, "uuids": list(event_uuids)},
        )
        _insert_events(conn, rows, processor_version)
        return len(rows)

    def emit_server_event(
        self,
        *,
        event_type: str,
        user_id: str | None,
        username: str = "",
        props: dict[str, Any] | None = None,
        event_id: str | None = None,
    ) -> str:
        """Insert one synthetic usage_events row for a server-side product event.

        ``event_id`` makes the write idempotent (``ON CONFLICT (id) DO
        NOTHING``) — see the DuckDB sibling for why.

        Mirrors ``UsageRepository.emit_server_event`` (DuckDB). ``props`` is
        serialized into the ``friction_tags`` JSONB column via
        ``CAST(:friction_tags AS JSONB)`` (the project's PG-JSONB write
        convention); ``session_id`` / ``session_file`` are server-synthetic so
        the NOT NULL constraints stay satisfied.
        """
        event_id = event_id or str(uuid.uuid4())
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO usage_events
                       (id, session_id, session_file, username, event_type,
                        is_error, source, occurred_at, processor_version,
                        friction_tags, user_id)
                       VALUES (:id, :session_id, :session_file, :username, :event_type,
                               FALSE, 'server', :occurred_at, 1,
                               CAST(:friction_tags AS JSONB), :user_id)
                       ON CONFLICT (id) DO NOTHING"""
                ),
                {
                    "id": event_id,
                    "session_id": f"server-{event_id[:8]}",
                    "session_file": f"server/{event_type}.jsonl",
                    "username": username or (user_id or "anonymous"),
                    "event_type": event_type,
                    "occurred_at": now,
                    "friction_tags": json.dumps(props) if props else None,
                    "user_id": user_id,
                },
            )
        return event_id

    def list_server_events(
        self,
        event_type: str,
        since: datetime,
        *,
        limit: int = 20000,
        after: tuple[datetime, str] | None = None,
    ) -> list[dict]:
        """See ``UsageRepository.list_server_events`` (DuckDB)."""
        sql = """SELECT id, user_id, username, occurred_at, friction_tags
                       FROM usage_events
                       WHERE event_type = :event_type AND source = 'server' AND occurred_at >= :since"""
        params: dict = {"event_type": event_type, "since": since, "lim": limit}
        if after is not None:
            sql += " AND (occurred_at, id) > (:after_ts, :after_id)"
            params["after_ts"], params["after_id"] = after
        sql += " ORDER BY occurred_at ASC, id ASC LIMIT :lim"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), params).fetchall()
        return [
            {"id": r[0], "user_id": r[1], "username": r[2], "occurred_at": r[3], "props": _decode_props(r[4])}
            for r in rows
        ]

    def get_server_event(self, event_id: str) -> dict | None:
        """See ``UsageRepository.get_server_event`` (DuckDB)."""
        if not event_id:
            return None
        with self._engine.connect() as conn:
            r = conn.execute(
                sa.text(
                    """SELECT id, user_id, username, occurred_at, friction_tags
                       FROM usage_events WHERE id = :id AND source = 'server'"""
                ),
                {"id": event_id},
            ).fetchone()
        if r is None:
            return None
        return {"id": r[0], "user_id": r[1], "username": r[2], "occurred_at": r[3], "props": _decode_props(r[4])}

    def upsert_summary(self, summary: dict, *, processor_version: int) -> None:
        """Upsert on session_file PK.

        Mirrors ``UsageRepository.upsert_summary`` (src/repositories/usage.py):
        the DO UPDATE SET refreshes every column, including ``username``,
        ``started_at`` and ``user_id``, so a session first processed before
        its user account existed gets its identity backfilled on reprocess.
        Postgres never hit the DuckDB ART secondary-index corruption
        (INCIDENT 2026-07-20); the shared schema simply no longer carries
        those secondary indexes, keeping write semantics identical across
        backends.
        """
        with self._engine.begin() as conn:
            self.upsert_summary_in(conn, summary, processor_version=processor_version)

    def upsert_summary_in(self, conn: sa.Connection, summary: dict, *, processor_version: int) -> None:
        conn.execute(sa.text(_SUMMARY_UPSERT_SQL), _summary_params(summary, processor_version))

    def purge_for_session(self, session_file: str) -> int:
        with self._engine.begin() as conn:
            rows = conn.execute(
                sa.text("DELETE FROM usage_events WHERE session_file = :sf RETURNING 1"),
                {"sf": session_file},
            ).all()
            events_deleted = len(rows)
            conn.execute(
                sa.text("DELETE FROM usage_session_summary WHERE session_file = :sf"),
                {"sf": session_file},
            )
        return events_deleted

    def session_keys_for_user(self, user_id: str, dir_names: Sequence[str] = ()) -> list[tuple[str, str]]:
        prefixes = [f"{name}/" for name in dir_names if name]
        params: dict[str, Any] = {"uid": user_id}
        where = ["user_id = :uid"]
        for i, prefix in enumerate(prefixes):
            where.append(f"starts_with(session_file, :p{i})")
            params[f"p{i}"] = prefix
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT session_file, session_id FROM usage_session_summary WHERE {' OR '.join(where)} "
                    'ORDER BY session_file COLLATE "C"'
                ),
                params,
            ).all()
        return [(r[0], r[1]) for r in rows]

    def own_file_summaries(self, client: str, client_session_id: str) -> list[dict]:
        base = "regexp_replace(session_file, '^.*/', '')"
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT session_file, user_id, uploaded_at FROM usage_session_summary "
                        "WHERE session_id = :sid AND origin IS NULL AND user_id IS NOT NULL AND ("
                        f"(:client = 'claude_code' AND {base} = :name) OR "
                        f"(:client = 'codex' AND starts_with({base}, 'rollout-') "
                        f"AND right({base}, char_length(:suffix)) = :suffix)"
                        ') ORDER BY session_file COLLATE "C"'
                    ),
                    {
                        "sid": client_session_id,
                        "client": client,
                        "name": f"{client_session_id}.jsonl",
                        "suffix": f"-{client_session_id}.jsonl",
                    },
                )
                .mappings()
                .all()
            )
        return [dict(row) for row in rows]

    def session_files_for_owner(self, session_id: str, user_id: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT session_file FROM usage_session_summary "
                    "WHERE session_id = :session_id AND user_id = :user_id ORDER BY session_file"
                ),
                {"session_id": session_id, "user_id": user_id},
            ).all()
        return [r[0] for r in rows]

    def session_ids_claimed_by_other_files(self, session_ids: Sequence[str], session_files: Sequence[str]) -> set[str]:
        ids = [i for i in dict.fromkeys(session_ids) if i]
        if not ids:
            return set()
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT session_id FROM usage_session_summary "
                    "WHERE session_id = ANY(:ids) AND NOT (session_file = ANY(:files))"
                ),
                {"ids": ids, "files": list(dict.fromkeys(session_files))},
            ).all()
        return {r[0] for r in rows}

    def purge_for_user(self, user_id: str) -> int:
        with self._engine.begin() as conn:
            events = conn.execute(
                sa.text("DELETE FROM usage_events WHERE user_id = :uid RETURNING 1"), {"uid": user_id}
            ).all()
            conn.execute(sa.text("DELETE FROM usage_session_summary WHERE user_id = :uid"), {"uid": user_id})
        return len(events)

    def delete_older_than(self, days: int, *, limit: int | None = None) -> int:
        """Retention prune; mirrors ``UsageRepository.delete_older_than``, including ``limit``
        (at most that many rows, oldest first, timestamp ties by id bytewise as on DuckDB). The
        DuckDB backend needs the bound; this one is normally called without it."""
        if limit is not None and limit < 1:
            raise ValueError("limit must be at least 1, or None for no limit")
        if limit is None:
            statement = sa.text(
                "DELETE FROM usage_events "
                "WHERE occurred_at < (CURRENT_TIMESTAMP - (:days * INTERVAL '1 day')) "
                "RETURNING 1"
            )
            params = {"days": days}
        else:
            statement = sa.text(
                "DELETE FROM usage_events WHERE id IN ("
                "SELECT id FROM usage_events "
                "WHERE occurred_at < (CURRENT_TIMESTAMP - (:days * INTERVAL '1 day')) "
                'ORDER BY occurred_at, id COLLATE "C" LIMIT :limit) '
                "RETURNING 1"
            )
            params = {"days": days, "limit": limit}
        with self._engine.begin() as conn:
            rows = conn.execute(statement, params).all()
        return len(rows)

    def count_events(self) -> int:
        """Total usage_events row count."""
        with self._engine.connect() as conn:
            v = conn.execute(sa.text("SELECT COUNT(*) FROM usage_events")).scalar()
        return int(v or 0)

    def reset_all(self, *, clear_processors: list[str] | None = None) -> dict[str, int]:
        """PG mirror of UsageRepository.reset_all. Owns its own transaction via
        engine.begin(); returns per-table deleted counts. When
        ``clear_processors`` is given, the matching ``session_processor_state``
        rows are deleted in the SAME transaction (reported under ``state_rows``)
        so the reprocess reset is all-or-nothing — see the DuckDB sibling."""
        out: dict[str, int] = {}
        with self._engine.begin() as conn:
            if clear_processors:
                state_rows = conn.execute(
                    sa.text("DELETE FROM session_processor_state WHERE processor_name = ANY(:names) RETURNING 1"),
                    {"names": list(clear_processors)},
                ).all()
                out["state_rows"] = len(state_rows)
            out["events"] = 0
            while True:
                deleted = conn.execute(
                    sa.text("DELETE FROM usage_events WHERE id IN (SELECT id FROM usage_events LIMIT :n)"),
                    {"n": _EVENT_DELETE_ROWS},
                ).rowcount
                out["events"] += deleted
                if deleted < _EVENT_DELETE_ROWS:
                    break
            for key, table in (
                ("session_summary", "usage_session_summary"),
                ("tool_daily", "usage_tool_daily"),
                ("marketplace_item_daily", "usage_marketplace_item_daily"),
                ("marketplace_item_window", "usage_marketplace_item_window"),
            ):
                rows = conn.execute(sa.text(f"DELETE FROM {table} RETURNING 1")).all()
                out[key] = len(rows)
        return out

    # ------------------------------------------------------------------
    # marketplace usage rollup producer (#728).  Mirrors UsageRepository.
    #
    # Same semantics as the DuckDB sibling: ``since_day=None`` is a FULL
    # rebuild (cutoff = earliest usage_events day); an explicit ``since_day``
    # is the cheap incremental refresh (scheduler-tick steady state).
    # Attribution/aggregation stay in ``services.session_processors.usage_lib``
    # (pure Python, shared) — only the SQL dialect differs here.
    # ------------------------------------------------------------------

    def _curated_flea_lookup(self, conn) -> tuple[set, dict, set]:
        curated_plugins = {
            r[0] for r in conn.execute(sa.text("SELECT DISTINCT name FROM marketplace_plugins")).fetchall()
        }
        flea_entities = {
            r[0]: r[1]
            for r in conn.execute(
                sa.text("SELECT synthetic_name, type FROM store_entities WHERE visibility_status='approved'")
            ).fetchall()
        }
        flea_plugins = {synthetic for synthetic, ent_type in flea_entities.items() if ent_type == "plugin"}
        return curated_plugins, flea_entities, flea_plugins

    def _bare_name_index(self) -> BareNameIndex | None:
        try:
            with self._engine.connect() as conn:
                curated = [
                    (r[0], r[1], r[2])
                    for r in conn.execute(
                        sa.text("SELECT marketplace_id, name, raw FROM marketplace_plugins")
                    ).fetchall()
                ]
                flea = [
                    (r[0], r[1], r[2])
                    for r in conn.execute(
                        sa.text(
                            "SELECT id, synthetic_name, type FROM store_entities WHERE visibility_status='approved'"
                        )
                    ).fetchall()
                ]
        except Exception:
            logger.warning("usage rollup: marketplace registry unreadable, bare names stay unattributed", exc_info=True)
            return None
        return load_bare_name_index(curated, flea)

    def _attribution_upgrade_due(self, conn) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT items_extracted FROM session_processor_state "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": _MARKETPLACE_ATTRIBUTION_TRACKER},
        ).fetchone()
        return row is None or row[0] is None or row[0] < MARKETPLACE_ATTRIBUTION_VERSION

    def _mark_attribution_upgraded(self, conn) -> None:
        conn.execute(
            sa.text(
                """
                INSERT INTO session_processor_state
                    (processor_name, session_file, username, processed_at, items_extracted)
                VALUES (:p, '__rollup__', 'system', :now, :v)
                ON CONFLICT (processor_name, session_file) DO UPDATE SET
                    processed_at = EXCLUDED.processed_at,
                    items_extracted = EXCLUDED.items_extracted
                """
            ),
            {"p": _MARKETPLACE_ATTRIBUTION_TRACKER, "now": datetime.now(UTC), "v": MARKETPLACE_ATTRIBUTION_VERSION},
        )

    def _last_30d_due(self, conn) -> bool:
        row = conn.execute(
            sa.text(
                "SELECT processed_at FROM session_processor_state "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": _MARKETPLACE_30D_TRACKER},
        ).fetchone()
        if row is None:
            return True
        last = row[0]
        if last is None:
            return True
        now = datetime.now(UTC)
        if last.tzinfo is None:
            last = last.replace(tzinfo=UTC)
        return (now - last).total_seconds() >= WINDOW_30D_REFRESH_SECONDS

    def _mark_last_30d_refreshed(self, conn) -> None:
        now = datetime.now(UTC)
        conn.execute(
            sa.text(
                """
                INSERT INTO session_processor_state
                    (processor_name, session_file, username, processed_at, items_extracted)
                VALUES (:p, '__rollup__', 'system', :now, 0)
                ON CONFLICT (processor_name, session_file) DO UPDATE SET
                    processed_at = EXCLUDED.processed_at
                """
            ),
            {"p": _MARKETPLACE_30D_TRACKER, "now": now},
        )

    def _rebuild_window(
        self,
        conn,
        period_label: str,
        cutoff_day,
        curated_plugins: set,
        flea_entities: dict,
        flea_plugins: set,
        bare_index: BareNameIndex | None = None,
    ) -> None:
        events = conn.execute(
            sa.text(
                """
                SELECT
                    CAST(NULL AS DATE) AS day,
                    user_id,
                    skill_name,
                    subagent_type,
                    command_name,
                    event_type,
                    COUNT(*) AS invocations,
                    SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                FROM usage_events
                WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :cutoff
                  AND (skill_name IS NOT NULL OR subagent_type IS NOT NULL OR command_name IS NOT NULL)
                GROUP BY 1, user_id, skill_name, subagent_type, command_name, event_type
                """
            ),
            {"cutoff": cutoff_day},
            execution_options=_ROLLUP_STREAM_OPTIONS,
        )
        buckets = _aggregate_events(
            events, curated_plugins, flea_entities, flea_plugins, group_by_day=False, bare_index=bare_index
        )
        conn.execute(
            sa.text("DELETE FROM usage_marketplace_item_window WHERE period_label = :pl"),
            {"pl": period_label},
        )
        if buckets:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO usage_marketplace_item_window
                        (period_label, source, type, parent_plugin, name, invocations, distinct_users)
                    VALUES (:pl, :source, :type, :parent, :name, :inv, :users)
                    """
                ),
                [
                    {
                        "pl": period_label,
                        "source": source,
                        "type": type_,
                        "parent": parent,
                        "name": name,
                        "inv": v["count"],
                        "users": len(v["users"]),
                    }
                    for (source, type_, parent, name), v in buckets.items()
                ],
            )

    def rebuild_rollups(
        self, *, since_day: date | None = None, force_30d: bool = False, upgrade_attribution: bool = False
    ) -> None:
        """PG mirror of UsageRepository.rebuild_rollups — identical semantics,
        one transaction via ``engine.begin()``.

        Intentionally still DELETE-then-bulk-INSERT here (unlike the DuckDB
        sibling's ON CONFLICT DO UPDATE): that rewrite works around a DuckDB
        1.5.4-only PRIMARY KEY index assertion bug, not a general SQL
        anti-pattern. Postgres has no equivalent issue with this pattern.
        """
        bare_index = self._bare_name_index()
        with self._engine.begin() as conn:
            stamp_attribution = (
                upgrade_attribution
                and bare_index is not None
                and bare_index.complete
                and self._attribution_upgrade_due(conn)
            )
            if stamp_attribution:
                since_day = None
                force_30d = True
            if since_day is None:
                row = conn.execute(
                    sa.text("SELECT MIN(CAST((occurred_at AT TIME ZONE 'UTC') AS DATE)) FROM usage_events")
                ).fetchone()
                since_day = row[0] if row and row[0] else datetime.now(UTC).date()

            curated_plugins, flea_entities, flea_plugins = self._curated_flea_lookup(conn)
            do_30d = force_30d or self._last_30d_due(conn)

            # ---- Legacy: usage_tool_daily (unchanged) ----
            conn.execute(sa.text("DELETE FROM usage_tool_daily WHERE day >= :since"), {"since": since_day})
            conn.execute(
                sa.text(
                    """
                    INSERT INTO usage_tool_daily
                        (day, tool_name, source, invocations, error_count, distinct_users, distinct_sessions)
                    SELECT
                        CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day,
                        tool_name,
                        source,
                        COUNT(*) AS invocations,
                        SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS error_count,
                        COUNT(DISTINCT username) AS distinct_users,
                        COUNT(DISTINCT session_id) AS distinct_sessions
                    FROM usage_events
                    WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :since
                      AND tool_name IS NOT NULL
                    GROUP BY day, tool_name, source
                    """
                ),
                {"since": since_day},
            )

            # ---- usage_marketplace_item_daily ----
            daily_events = conn.execute(
                sa.text(
                    """
                    SELECT
                        CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day,
                        user_id,
                        skill_name,
                        subagent_type,
                        command_name,
                        event_type,
                        COUNT(*) AS invocations,
                        SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                    FROM usage_events
                    WHERE CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) >= :since
                      AND (skill_name IS NOT NULL OR subagent_type IS NOT NULL OR command_name IS NOT NULL)
                    GROUP BY 1, user_id, skill_name, subagent_type, command_name, event_type
                    """
                ),
                {"since": since_day},
                execution_options=_ROLLUP_STREAM_OPTIONS,
            )
            daily_buckets = _aggregate_events(
                daily_events, curated_plugins, flea_entities, flea_plugins, group_by_day=True, bare_index=bare_index
            )
            conn.execute(sa.text("DELETE FROM usage_marketplace_item_daily WHERE day >= :since"), {"since": since_day})
            if daily_buckets:
                conn.execute(
                    sa.text(
                        """
                        INSERT INTO usage_marketplace_item_daily
                            (day, source, type, parent_plugin, name, count, distinct_users, error_count)
                        VALUES (:day, :source, :type, :parent, :name, :count, :users, :errors)
                        """
                    ),
                    [
                        {
                            "day": day,
                            "source": source,
                            "type": type_,
                            "parent": parent,
                            "name": name,
                            "count": v["count"],
                            "users": len(v["users"]),
                            "errors": v["errors"],
                        }
                        for (day, source, type_, parent, name), v in daily_buckets.items()
                    ],
                )

            # ---- usage_marketplace_item_window period_label='last_7d' (full) ----
            cutoff_7d = (datetime.now(UTC) - timedelta(days=7)).date()
            self._rebuild_window(conn, "last_7d", cutoff_7d, curated_plugins, flea_entities, flea_plugins, bare_index)

            # ---- usage_marketplace_item_window period_label='last_30d' (hourly) ----
            if do_30d:
                cutoff_30d = (datetime.now(UTC) - timedelta(days=30)).date()
                self._rebuild_window(
                    conn, "last_30d", cutoff_30d, curated_plugins, flea_entities, flea_plugins, bare_index
                )
                self._mark_last_30d_refreshed(conn)

            if stamp_attribution:
                self._mark_attribution_upgraded(conn)


def _decode_props(raw) -> dict:
    """``friction_tags`` → the ``props`` dict ``emit_server_event`` wrote (``{}``
    when NULL or not an object). One copy per module, matching the pair's style."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}
