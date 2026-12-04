"""Repository for usage_events and usage_session_summary tables (schema v41)."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Generator, Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import duckdb

from services.session_processors.usage_lib import (
    _MARKETPLACE_30D_TRACKER,
    _MARKETPLACE_ATTRIBUTION_TRACKER,
    MARKETPLACE_ATTRIBUTION_VERSION,
    WINDOW_30D_REFRESH_SECONDS,
    _aggregate_events,
)
from src.marketplace_item_index import BareNameIndex, load_bare_name_index
from src.query_deadline import arm_query_deadline
from src.repository_errors import RequiresPostgresBackend
from src.session_telemetry.folder import folder_counts

logger = logging.getLogger(__name__)

# Group-by buckets shared by the /telemetry/query endpoint. The first element
# is the SQL expression, the second a stable alias the UI keys on.
_GROUP_BY_COLUMNS = {
    "day": ("CAST(occurred_at AS DATE)", "day"),
    "username": ("username", "username"),
    "tool_name": ("tool_name", "tool_name"),
    "source": ("source", "source"),
    "ref_id": ("ref_id", "ref_id"),
}


def _until_end(until: date) -> datetime:
    return datetime.combine(until + timedelta(days=1), time.min, UTC)


def _activity_params(since: datetime, user_id: str | None = None, until: date | None = None) -> dict:
    today = datetime.now(UTC).date()
    params: dict = {
        "since": since,
        "since_day": (since.astimezone(UTC) if since.tzinfo else since).date(),
        "until": today if until is None else min(until, today),
    }
    if until is not None:
        params["until_end"] = _until_end(until)
    if user_id is not None:
        params["user_id"] = user_id
    return params


_ACTIVITY_ROLLUP_CTES = """
    per_session AS (
        SELECT user_id, session, BOOL_OR(counted) AS counted, SUM(tokens) AS tokens, SUM(prompts) AS prompts
        FROM active
        GROUP BY user_id, session
    ),
    day_counts AS (
        SELECT user_id, COUNT(*) AS active_days
        FROM (SELECT DISTINCT user_id, day FROM active WHERE counted) d
        GROUP BY user_id
    ),
    days AS (
        SELECT
            user_id,
            SUM(CASE WHEN counted THEN 1 ELSE 0 END) AS sessions,
            COALESCE(SUM(tokens), 0) AS tokens,
            COALESCE(SUM(prompts), 0) AS prompts,
            SUM(CASE WHEN prompts > 0 THEN 1 ELSE 0 END) AS prompted_sessions
        FROM per_session
        GROUP BY user_id
    ),
    tools AS (
        SELECT a.user_id, COALESCE(SUM(o.distinct_tools), 0) AS tools_used
        FROM active_sessions a
        JOIN (
            SELECT user_id, session, MAX(distinct_tools) AS distinct_tools FROM owned GROUP BY user_id, session
        ) o ON o.user_id = a.user_id AND o.session = a.session
        GROUP BY a.user_id
    )"""

_ACTIVITY_ROLLUP_SELECT = """
    SELECT
        d.user_id,
        COALESCE(c.active_days, 0) AS active_days,
        d.sessions,
        d.prompts,
        d.prompted_sessions,
        COALESCE(t.tools_used, 0) AS tools_used,
        d.tokens
    FROM days d
    LEFT JOIN day_counts c ON c.user_id = d.user_id
    LEFT JOIN tools t ON t.user_id = d.user_id
    ORDER BY prompts DESC, tokens DESC, active_days DESC, sessions DESC
"""

_ACTIVITY_ROLLUP = f"{_ACTIVITY_ROLLUP_CTES}{_ACTIVITY_ROLLUP_SELECT}"

_ACTIVITY_BY_DAY = """
    SELECT day, COUNT(DISTINCT CASE WHEN counted THEN session END), COALESCE(SUM(prompts), 0), COALESCE(SUM(tokens), 0)
    FROM active
    GROUP BY day
    ORDER BY 1
"""

_ACTIVITY_STRIP = f"""{_ACTIVITY_ROLLUP_CTES},
    strip_rollup AS ({_ACTIVITY_ROLLUP_SELECT}),
    strip_days(day, sessions, prompts, tokens) AS ({_ACTIVITY_BY_DAY})
    SELECT 'total', user_id, active_days, sessions, prompts, prompted_sessions, tools_used, tokens,
           NULL, NULL, NULL, NULL
    FROM strip_rollup
    UNION ALL
    SELECT 'day', NULL, NULL, NULL, NULL, NULL, NULL, NULL, day, sessions, prompts, tokens
    FROM strip_days
    ORDER BY 9 NULLS FIRST
"""


def _activity_rows(rows: Sequence) -> list[dict]:
    return [
        {
            "user_id": r[0],
            "active_days": int(r[1] or 0),
            "sessions": int(r[2] or 0),
            "prompts": int(r[3] or 0),
            "prompted_sessions": int(r[4] or 0),
            "tools_used": int(r[5] or 0),
            "tokens": int(r[6] or 0),
        }
        for r in rows
    ]


def _activity_days(rows: Sequence) -> list[dict]:
    return [{"day": d.isoformat(), "sessions": int(n), "prompts": int(p), "tokens": int(t)} for d, n, p, t in rows]


_ACTIVE_FROM_TOKEN_GROUPS = """active AS (
            SELECT
                user_id,
                session,
                day,
                basis <> 'prompt' AS counted,
                input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens AS tokens,
                prompts
            FROM token_groups
        )"""

_TOKEN_GROUPS = """
    SELECT
        user_id,
        session,
        day,
        model,
        basis,
        SUM(turns),
        SUM(input_tokens),
        SUM(output_tokens),
        SUM(cache_read_tokens),
        SUM(cache_creation_tokens),
        SUM(long_prompt_input_tokens),
        SUM(long_prompt_output_tokens),
        SUM(long_prompt_cache_read_tokens),
        SUM(long_prompt_cache_creation_tokens),
        SUM(prompts)
    FROM token_groups
    GROUP BY user_id, session, day, model, basis
    ORDER BY user_id, session, day, basis, model
"""


_HOME_SESSIONS = """
    home_sessions AS (
        SELECT
            session,
            BOOL_OR(basis <> 'prompt') AS counted,
            SUM(prompts) AS prompts,
            SUM(input_tokens) AS input_tokens,
            SUM(output_tokens) AS output_tokens,
            SUM(cache_read_tokens) AS cache_read_tokens,
            SUM(cache_creation_tokens) AS cache_creation_tokens
        FROM home_rows
        GROUP BY session
    )
"""


_HOME_TOTALS = ("prompts", "input_tokens", "output_tokens", "cache_read", "cache_creation")


def _home_stats(rows: Sequence, cwds: Sequence) -> dict:
    active = [(session, folder, True) for session, folder, counted, *_ in rows if counted]
    projects, covered = folder_counts(active, cwds)
    return {
        "sessions": len(active),
        **{key: sum(int(r[i] or 0) for r in rows) for i, key in enumerate(_HOME_TOTALS, start=3)},
        "projects": projects,
        "projects_covered": covered,
    }


def _sessions_series(rows: Sequence) -> dict[date, dict]:
    return {
        r[0]: {
            "active_seconds": int(r[1] or 0),
            "wall_seconds": int(r[2] or 0),
            "sessions": int(r[3] or 0),
            "prompts": int(r[4] or 0),
            "tokens": int(r[5] or 0),
            "tool_calls": int(r[6] or 0),
            "unattributed_prompts": int(r[7] or 0),
            "unattributed_tokens": int(r[8] or 0),
        }
        for r in rows
    }


def _token_group_rows(rows: Sequence) -> list[dict]:
    return [
        {
            "user_id": r[0],
            "session": r[1],
            "day": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
            "model": r[3],
            "basis": r[4],
            "turns": None if r[5] is None else int(r[5]),
            "input": int(r[6] or 0),
            "output": int(r[7] or 0),
            "cache_read": int(r[8] or 0),
            "cache_creation": int(r[9] or 0),
            "long_prompt": {
                "input": int(r[10] or 0),
                "output": int(r[11] or 0),
                "cache_read": int(r[12] or 0),
                "cache_creation": int(r[13] or 0),
            },
            "prompts": int(r[14] or 0),
        }
        for r in rows
    ]


def _session_day_rows(rows: Sequence) -> list[dict]:
    return [
        {
            "user_id": r[0],
            "username": r[1],
            "day": r[2].isoformat() if hasattr(r[2], "isoformat") else str(r[2]),
            "sessions": int(r[3] or 0),
            "prompts": int(r[4] or 0),
            "input": int(r[5] or 0),
            "output": int(r[6] or 0),
            "cache_read": int(r[7] or 0),
            "cache_creation": int(r[8] or 0),
        }
        for r in rows
    ]


class UsageRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    # ------------------------------------------------------------------
    # telemetry aggregate reads (DuckDB).  Mirrored in UsagePgRepository.
    # ------------------------------------------------------------------

    @staticmethod
    def _events_where(filters: dict) -> tuple[str, list]:
        """Compose a parametrised WHERE clause over usage_events.

        ``filters`` keys (all optional except ``since``):
          since (datetime, required), username, tool_name, source,
          event_type, only_errors (bool), q (free-text).
        """
        where = ["occurred_at >= ?"]
        params: list = [filters["since"]]
        if filters.get("username"):
            where.append("username = ?")
            params.append(filters["username"])
        if filters.get("tool_name"):
            where.append("tool_name = ?")
            params.append(filters["tool_name"])
        if filters.get("source"):
            where.append("source = ?")
            params.append(filters["source"])
        if filters.get("event_type"):
            where.append("event_type = ?")
            params.append(filters["event_type"])
        if filters.get("only_errors"):
            where.append("is_error = TRUE")
        if filters.get("q"):
            where.append("(tool_name LIKE ? OR skill_name LIKE ? OR subagent_type LIKE ? OR command_name LIKE ?)")
            like = f"%{filters['q']}%"
            params.extend([like, like, like, like])
        return " AND ".join(where), params

    def summary_top_tools(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """SELECT tool_name, source, COUNT(*) AS n
               FROM usage_events
               WHERE occurred_at >= ? AND tool_name IS NOT NULL
               GROUP BY tool_name, source ORDER BY n DESC LIMIT ?""",
            [cutoff, limit],
        ).fetchall()
        return [{"tool_name": r[0], "source": r[1], "invocations": int(r[2])} for r in rows]

    def summary_top_users(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """SELECT username, COUNT(*) AS n FROM usage_events
               WHERE occurred_at >= ? GROUP BY username ORDER BY n DESC LIMIT ?""",
            [cutoff, limit],
        ).fetchall()
        return [{"username": r[0], "tool_calls": int(r[1])} for r in rows]

    def summary_error_rate(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """SELECT tool_name, COUNT(*) AS n,
                      SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS err
               FROM usage_events
               WHERE occurred_at >= ? AND tool_name IS NOT NULL
               GROUP BY tool_name HAVING COUNT(*) > 0 ORDER BY n DESC LIMIT ?""",
            [cutoff, limit],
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
        rows = self.conn.execute(
            """SELECT json_extract_string(params, '$.client') AS client,
                      COUNT(*) AS n,
                      COUNT(DISTINCT user_id) AS users,
                      SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END) AS failed
               FROM audit_log
               WHERE timestamp >= ? AND action = 'mcp.tool_call'
               GROUP BY client ORDER BY n DESC, client LIMIT ?""",
            [cutoff, limit],
        ).fetchall()
        return [
            {"client": r[0] or None, "tool_calls": int(r[1]), "users": int(r[2]), "failed": int(r[3] or 0)} for r in rows
        ]

    def summary_dau(self, start_date: date) -> dict[date, int]:
        """DAU map: day → distinct active users, for days >= start_date."""
        rows = self.conn.execute(
            """SELECT CAST(occurred_at AS DATE) AS day, COUNT(DISTINCT username) AS n
               FROM usage_events
               WHERE CAST(occurred_at AS DATE) >= ?
               GROUP BY day ORDER BY day""",
            [start_date],
        ).fetchall()
        return {r[0]: int(r[1]) for r in rows}

    _ACTIVE_SESSION_DAYS = """
        owned AS (
            SELECT
                user_id,
                session_file AS session,
                started_at,
                ended_at,
                user_messages,
                distinct_tools,
                primary_model,
                COALESCE(input_tokens, 0) AS input_tokens,
                COALESCE(output_tokens, 0) AS output_tokens,
                COALESCE(cache_read_tokens, 0) AS cache_read_tokens,
                COALESCE(cache_creation_tokens, 0) AS cache_creation_tokens
            FROM usage_session_summary
            WHERE user_id IS NOT NULL {user_filter}
        ),
        summaries AS (
            SELECT
                *,
                CAST(started_at AS DATE) AS start_day,
                GREATEST(
                    CAST(started_at AS DATE),
                    LEAST(CAST(GREATEST(started_at, COALESCE(ended_at, started_at)) AS DATE), CAST($until AS DATE))
                ) AS end_day,
                started_at >= $since AS in_window
            FROM owned
            WHERE GREATEST(started_at, COALESCE(ended_at, started_at)) >= $since {until_filter}
        ),
        span_days AS (
            SELECT s.*, d.day, d.day = s.start_day AND s.in_window AS priced
            FROM summaries s, LATERAL (
                SELECT CAST(unnest(generate_series(
                    CAST(GREATEST(s.start_day, CAST($since_day AS DATE)) AS TIMESTAMP),
                    CAST(s.end_day AS TIMESTAMP),
                    INTERVAL 1 DAY
                )) AS DATE) AS day
            ) d
        ),
        token_groups AS (
            SELECT
                user_id,
                session,
                day,
                CASE WHEN priced THEN primary_model END AS model,
                CASE WHEN priced THEN 'session' ELSE 'span' END AS basis,
                CAST(NULL AS BIGINT) AS turns,
                CASE WHEN priced THEN input_tokens ELSE 0 END AS input_tokens,
                CASE WHEN priced THEN output_tokens ELSE 0 END AS output_tokens,
                CASE WHEN priced THEN cache_read_tokens ELSE 0 END AS cache_read_tokens,
                CASE WHEN priced THEN cache_creation_tokens ELSE 0 END AS cache_creation_tokens,
                0 AS long_prompt_input_tokens,
                0 AS long_prompt_output_tokens,
                0 AS long_prompt_cache_read_tokens,
                0 AS long_prompt_cache_creation_tokens,
                CASE WHEN priced THEN COALESCE(user_messages, 0) ELSE 0 END AS prompts
            FROM span_days
        ),
        {active},
        active_sessions AS (
            SELECT DISTINCT user_id, session FROM active WHERE counted
        )
    """

    def _active_session_days(
        self,
        since: datetime,
        user_id: str | None = None,
        *,
        user_ids: Sequence[str] | None = None,
        until: date | None = None,
    ) -> tuple[str, dict]:
        params = _activity_params(since, user_id, until)
        if user_ids is not None:
            params["user_ids"] = list(user_ids)
            user_filter = "AND list_contains($user_ids, user_id)"
        else:
            user_filter = "" if user_id is None else "AND user_id = $user_id"
        until_filter = "" if until is None else "AND started_at < $until_end"
        ctes = self._ACTIVE_SESSION_DAYS.format(
            user_filter=user_filter, until_filter=until_filter, active=_ACTIVE_FROM_TOKEN_GROUPS
        )
        return ctes, params

    def activity_token_groups(
        self, since: datetime, user_ids: Sequence[str] | None = None, until: date | None = None
    ) -> list[dict]:
        if user_ids is not None and not user_ids:
            return []
        ctes, params = self._active_session_days(since, user_ids=user_ids, until=until)
        return _token_group_rows(self.conn.execute(f"WITH {ctes} {_TOKEN_GROUPS}", params).fetchall())

    def summary_active_days_by_user(self, since: datetime, user_id: str | None = None) -> list[dict]:
        """Per-user activity over ``[since, now)``, grouped by ``user_id``
        (legacy rows with no ``user_id`` are excluded, the same rule as
        ``list_sessions_for_user_self``).

        DuckDB has no ``usage_turns``, so a session counts on every day from
        its ``started_at`` to its ``ended_at`` that falls in the window:
        ``active_days`` and ``sessions`` cover every session active in the
        window, even one that started before it, and ``tools_used`` sums
        ``distinct_tools`` over those same sessions. ``prompts``,
        ``prompted_sessions`` and ``tokens`` stay keyed on session start,
        because a summary cannot say when inside the session they happened.
        The Postgres sibling places days and tokens by turn time instead.

        Powers two surfaces on ``/me/activity``: the caller's own "Your
        activity" strip (``user_id`` narrows to a single row) and, behind the
        ``activity_leaderboard`` switch, the cross-user community leaderboard
        (``user_id=None`` returns every active user).

        ``tools_used`` is an approximation of "how many different tools you
        reached for", not a true period-wide distinct count: a tool used in
        many sessions is counted every time.
        """
        ctes, params = self._active_session_days(since, user_id)
        return _activity_rows(self.conn.execute(f"WITH {ctes}, {_ACTIVITY_ROLLUP}", params).fetchall())

    def summary_activity_by_day(self, user_id: str | None, since: datetime) -> list[dict]:
        """Sessions active and prompts on each day of ``[since, now)`` for one
        user: sessions by the rule of :meth:`summary_active_days_by_user`,
        prompts on the day their session started. Days with neither are
        absent."""
        ctes, params = self._active_session_days(since, user_id)
        return _activity_days(self.conn.execute(f"WITH {ctes} {_ACTIVITY_BY_DAY}", params).fetchall())

    def summary_activity_strip(self, user_id: str, since: datetime) -> tuple[list[dict], list[dict]]:
        return self.summary_active_days_by_user(since, user_id=user_id), self.summary_activity_by_day(user_id, since)

    def summary_slow_actions(self, cutoff: datetime, limit: int = 10) -> list[dict]:
        """Percentile latency per audit action over the window. Uses
        approx_quantile; on failure falls back to pulling raw durations and
        computing percentiles in Python."""
        from src.audit_events import OWNER_ONLY_ACTIONS

        owner_only = sorted(OWNER_ONLY_ACTIONS)
        try:
            rows = self.conn.execute(
                f"""SELECT action,
                          approx_quantile(duration_ms, 0.5)  AS p50,
                          approx_quantile(duration_ms, 0.95) AS p95,
                          approx_quantile(duration_ms, 0.99) AS p99,
                          MAX(duration_ms) AS max_ms,
                          COUNT(*) AS n
                   FROM audit_log
                   WHERE timestamp >= ? AND duration_ms IS NOT NULL AND duration_ms > 0
                     AND action NOT IN ({",".join("?" for _ in owner_only)})
                   GROUP BY action HAVING n >= 5
                   ORDER BY p95 DESC LIMIT ?""",
                [cutoff, *owner_only, limit],
            ).fetchall()
            return [
                {
                    "action": r[0],
                    "p50": int(r[1] or 0),
                    "p95": int(r[2] or 0),
                    "p99": int(r[3] or 0),
                    "max_ms": int(r[4] or 0),
                    "n": int(r[5]),
                }
                for r in rows
            ]
        except Exception:
            raw = self.conn.execute(
                """SELECT action, duration_ms FROM audit_log
                   WHERE timestamp >= ? AND duration_ms IS NOT NULL AND duration_ms > 0""",
                [cutoff],
            ).fetchall()
            return _slow_actions_from_raw(raw, limit)

    def summary_query_telemetry(self, cutoff: datetime, limit: int = 10) -> dict:
        """On-demand aggregation over the query-telemetry audit rows (#410).

        Aggregates ``audit_log`` rows with action ∈ {query.remote, query.local,
        snapshot.create} written by ``app/api/query.py`` / ``app/api/v2_scan.py``.
        The queried table id is parsed from ``resource`` (``table:<id>`` or
        ``table:<id>:as:<snapshot>``); rows without a table resource (``adhoc``)
        count toward totals but not the per-table ranking. ``scan_bytes`` is
        summed from ``params.$.bytes_scanned`` (NULL on the local path).

        The recorded value is the full path the SQL named, parsed by a
        best-effort regex, so it is neither guaranteed to name a real table nor
        to be spelled as the registry id. Paths are grouped as recorded in SQL
        and then folded onto the registry id that owns them
        (``_registry_identity_keys``): a resolved path is reported under that
        id and marked ``registered``, an unresolved one is reported verbatim
        and marked unregistered. Rows are split by outcome (``failed``) and
        ranked by *successful* queries: an id that never resolved cannot
        outrank a table with genuine usage just by being retried.

        Returns:
            top_tables: [{table_id, queries, failed, registered, scan_bytes,
                          remote, local}]
            frequency:  [{day, table_id, remote, local}]
            total_scan_bytes, remote_queries, local_queries, snapshot_creates
        """
        # ``table:<id>`` or ``table:<id>:as:<name>`` → <id>. split_part on the
        # 4-char-stripped tail (drop the leading "table:") then cut any ":as:".
        # lower(): registry ids are lowercased at registration, and rows
        # written before the parser lowercased its output can carry mixed
        # case — fold both so a table is one row and the registry join
        # is not a byte comparison (Devin Review on #1121).
        table_id_expr = "lower(split_part(substr(resource, 7), ':as:', 1))"
        bytes_expr = "TRY_CAST(json_extract_string(params, '$.bytes_scanned') AS BIGINT)"
        # `result` is 'success' or an 'error.<code>' string; NULL on rows
        # written before the column existed, which count as neither.
        failed_expr = "SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END)"

        # Every spelling a registered table can appear under in query SQL.
        # Oldest-registered-first so a spelling two rows claim resolves to the
        # same row the RBAC gate picks.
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
                for r in self.conn.execute(
                    """SELECT id, name, source_type, bucket, source_table, bq_fqn
                       FROM table_registry
                       ORDER BY registered_at, id"""
                ).fetchall()
            ],
            _configured_bq_data_project(),
        )

        # Per-table ranking (only rows that carry a table resource). Grouped by
        # the recorded path and ranked AFTER the fold onto registry ids, so a
        # table queried under two spellings ranks on its combined volume — the
        # LIMIT therefore cannot be pushed into SQL.
        top_rows = self.conn.execute(
            f"""SELECT {table_id_expr} AS table_id,
                       COUNT(*) AS queries,
                       {failed_expr} AS failed,
                       COALESCE(SUM({bytes_expr}), 0) AS scan_bytes,
                       SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                       SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                FROM audit_log
                WHERE timestamp >= ?
                  AND action IN ('query.remote', 'query.local', 'snapshot.create')
                  AND resource LIKE 'table:%'
                GROUP BY table_id""",
            [cutoff],
        ).fetchall()
        top_tables = _merge_top_tables(top_rows, identity_keys, limit)

        # Per-day per-table remote/local frequency (table rows only).
        freq_rows = self.conn.execute(
            f"""SELECT CAST(timestamp AS DATE) AS day,
                       {table_id_expr} AS table_id,
                       SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                       SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                FROM audit_log
                WHERE timestamp >= ?
                  AND action IN ('query.remote', 'query.local')
                  AND resource LIKE 'table:%'
                GROUP BY day, table_id
                ORDER BY day DESC, (remote + local) DESC""",
            [cutoff],
        ).fetchall()
        frequency = _merge_frequency(freq_rows, identity_keys)

        # Window totals across all query-telemetry rows (incl. adhoc).
        totals = self.conn.execute(
            f"""SELECT COALESCE(SUM({bytes_expr}), 0) AS total_scan_bytes,
                       SUM(CASE WHEN action = 'query.remote'    THEN 1 ELSE 0 END) AS remote,
                       SUM(CASE WHEN action = 'query.local'     THEN 1 ELSE 0 END) AS local,
                       SUM(CASE WHEN action = 'snapshot.create' THEN 1 ELSE 0 END) AS snaps
                FROM audit_log
                WHERE timestamp >= ?
                  AND action IN ('query.remote', 'query.local', 'snapshot.create')""",
            [cutoff],
        ).fetchone()
        return {
            "top_tables": top_tables,
            "frequency": frequency,
            "total_scan_bytes": int(totals[0] or 0),
            "remote_queries": int(totals[1] or 0),
            "local_queries": int(totals[2] or 0),
            "snapshot_creates": int(totals[3] or 0),
        }

    def table_usage_ranking(self, *, since: datetime, until: datetime, user_id: str | None = None) -> list[dict]:
        table_id_expr = "lower(split_part(substr(resource, 7), ':as:', 1))"
        failed_expr = "SUM(CASE WHEN result LIKE 'error%' THEN 1 ELSE 0 END)"
        identity_keys = _registry_identity_keys(
            [
                {"id": r[0], "name": r[1], "source_type": r[2], "bucket": r[3], "source_table": r[4], "bq_fqn": r[5]}
                for r in self.conn.execute(
                    """SELECT id, name, source_type, bucket, source_table, bq_fqn
                       FROM table_registry
                       ORDER BY registered_at, id"""
                ).fetchall()
            ],
            _configured_bq_data_project(),
        )
        where = (
            "timestamp >= ? AND timestamp < ? AND action IN ('query.remote', 'query.local') AND resource LIKE 'table:%'"
        )
        args: list = [since, until]
        if user_id is not None:
            where += " AND user_id = ?"
            args.append(user_id)
        rows = self.conn.execute(
            f"""SELECT {table_id_expr} AS table_id,
                       COUNT(*) AS queries,
                       {failed_expr} AS failed,
                       0 AS scan_bytes,
                       SUM(CASE WHEN action = 'query.remote' THEN 1 ELSE 0 END) AS remote,
                       SUM(CASE WHEN action = 'query.local'  THEN 1 ELSE 0 END) AS local
                FROM audit_log
                WHERE {where}
                GROUP BY table_id""",
            args,
        ).fetchall()
        return _merge_top_tables(rows, identity_keys, 0)

    def telemetry_facets(self, since: datetime) -> dict:
        users = self.conn.execute(
            "SELECT username, COUNT(*) AS n FROM usage_events WHERE occurred_at >= ? "
            "AND username IS NOT NULL GROUP BY username ORDER BY n DESC LIMIT 50",
            [since],
        ).fetchall()
        tools = self.conn.execute(
            "SELECT tool_name, COUNT(*) AS n FROM usage_events WHERE occurred_at >= ? "
            "AND tool_name IS NOT NULL GROUP BY tool_name ORDER BY n DESC LIMIT 50",
            [since],
        ).fetchall()
        sources = self.conn.execute(
            "SELECT source, COUNT(*) AS n FROM usage_events WHERE occurred_at >= ? "
            "AND source IS NOT NULL GROUP BY source ORDER BY n DESC LIMIT 20",
            [since],
        ).fetchall()
        event_types = self.conn.execute(
            "SELECT event_type, COUNT(*) AS n FROM usage_events WHERE occurred_at >= ? "
            "AND event_type IS NOT NULL GROUP BY event_type ORDER BY n DESC LIMIT 20",
            [since],
        ).fetchall()
        return {
            "users": [{"value": r[0], "count": r[1]} for r in users],
            "tools": [{"value": r[0], "count": r[1]} for r in tools],
            "sources": [{"value": r[0], "count": r[1]} for r in sources],
            "event_types": [{"value": r[0], "count": r[1]} for r in event_types],
        }

    def telemetry_kpis(self, filters: dict) -> dict:
        where_sql, params = self._events_where(filters)
        row = self.conn.execute(
            f"""SELECT COUNT(*),
                      COUNT(DISTINCT username),
                      COUNT(DISTINCT tool_name),
                      SUM(CASE WHEN is_error THEN 1 ELSE 0 END)
               FROM usage_events WHERE {where_sql}""",
            params,
        ).fetchone()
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
        """Filtered + optionally grouped read against usage_events.

        ``group_by`` ∈ {None, 'day', 'username', 'tool_name', 'source', 'ref_id'}.
        When grouped returns one bucket per row; when ungrouped returns raw events.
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
            total_buckets = int(
                self.conn.execute(
                    f"SELECT COUNT(DISTINCT {expr}) FROM usage_events WHERE {where_sql}",
                    params,
                ).fetchone()[0]
                or 0
            )
            rows = self.conn.execute(
                f"""SELECT {expr} AS bucket,
                           COUNT(*) AS invocations,
                           COUNT(DISTINCT username) AS distinct_users,
                           COUNT(DISTINCT session_id) AS distinct_sessions,
                           SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                    FROM usage_events WHERE {where_sql}
                    GROUP BY {expr}
                    ORDER BY {order_expr} {sort_dir}
                    LIMIT ? OFFSET ?""",
                params + [limit, offset],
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
        total = int(
            self.conn.execute(
                f"SELECT COUNT(*) FROM usage_events WHERE {where_sql}",
                params,
            ).fetchone()[0]
            or 0
        )
        rows = self.conn.execute(
            f"""SELECT {",".join(_COLS)}
               FROM usage_events WHERE {where_sql}
               ORDER BY {order_expr} {sort_dir}
               LIMIT ? OFFSET ?""",
            params + [limit, offset],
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
    # admin telemetry export + text-to-SQL execution (DuckDB).
    # Mirrored in UsagePgRepository.
    # ------------------------------------------------------------------

    @staticmethod
    def _export_where(filters: dict) -> tuple[str, list]:
        """Compose the WHERE clause for the admin export.

        Unlike ``_events_where`` every key is optional:
          since (datetime), until (datetime), username, source.
        """
        where, params = ["1=1"], []
        if filters.get("since") is not None:
            where.append("occurred_at >= ?")
            params.append(filters["since"])
        if filters.get("until") is not None:
            where.append("occurred_at < ?")
            params.append(filters["until"])
        if filters.get("username"):
            where.append("username = ?")
            params.append(filters["username"])
        if filters.get("source"):
            where.append("source = ?")
            params.append(filters["source"])
        return " AND ".join(where), params

    def export_events(self, filters: dict, *, timeout_ms: int) -> tuple[list[str], Generator[tuple]]:
        where_sql, params = self._export_where(filters)
        deadline = arm_query_deadline(self.conn, timeout_ms / 1000)
        try:
            rel = self.conn.execute(
                f"SELECT * FROM usage_events WHERE {where_sql} ORDER BY occurred_at",
                params,
            )
            cols = [d[0] for d in rel.description]
            rows = rel.fetchall()
        except duckdb.InterruptException as exc:
            raise TimeoutError(f"export exceeded {timeout_ms} ms") from exc
        finally:
            if deadline is not None:
                deadline.cancel()
        return cols, (row for row in rows)

    def execute_readonly_select(self, sql: str, *, max_rows: int, timeout_ms: int) -> tuple[list[str], list[tuple]]:
        """Execute a caller-validated SELECT (usage.ask) on this backend.

        The caller MUST pass the statement through
        ``src.usage_ask.validate_select_only`` first — this method adds no
        validation of its own. Returns ``(columns, rows)``.
        """
        self.conn.execute("BEGIN TRANSACTION")
        deadline = arm_query_deadline(self.conn, timeout_ms / 1000)
        try:
            rel = self.conn.execute(sql)
            cols = [d[0] for d in rel.description]
            rows = rel.fetchmany(max_rows)
        except duckdb.InterruptException as exc:
            raise TimeoutError(f"query exceeded {timeout_ms} ms") from exc
        finally:
            if deadline is not None:
                deadline.cancel()
            self.conn.execute("ROLLBACK")
        return cols, rows

    # ------------------------------------------------------------------
    # /home status frame (DuckDB).  Source: app.api.me.compute_home_stats.
    # ------------------------------------------------------------------

    def home_stats(self, user_id: str, username: str, since: datetime) -> dict:
        ctes, params = self._active_session_days(since, user_id)
        rows = self.conn.execute(
            f"""
            WITH {ctes}, home_rows AS (SELECT * FROM token_groups), {_HOME_SESSIONS}
            SELECT session, NULL, counted, prompts, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens
            FROM home_sessions
            """,
            params,
        ).fetchall()
        cwds = self.conn.execute(
            """
            SELECT DISTINCT session_file, cwd FROM usage_events
            WHERE (user_id = ? OR username = ?)
              AND cwd IS NOT NULL
              AND occurred_at >= ?
            """,
            [user_id, username, since],
        ).fetchall()
        return _home_stats(rows, cwds)

    # ------------------------------------------------------------------
    # session summary aggregate reads (DuckDB).
    # ------------------------------------------------------------------

    @staticmethod
    def _anchor_col(anchor: str | None) -> str:
        """The column the sessions browser windows on.

        'started' windows on when the analyst ran the session; 'uploaded'
        (the browser's default) on when it ARRIVED, so late queue catch-ups
        stay visible in recent windows. COALESCE guards rows that predate the
        v105 backfill. Shared by `_sessions_where` and `sessions_facets` —
        a facet computed on a different anchor than the listing it filters
        can offer a value with no rows, or omit one whose rows are on screen.
        """
        return "COALESCE(uploaded_at, started_at)" if anchor == "uploaded" else "started_at"

    @staticmethod
    def _sessions_where(filters: dict) -> tuple[str, list]:
        # anchor: 'started' windows on when the analyst ran the session;
        # 'uploaded' (browser default) on when it ARRIVED — late queue
        # catch-ups stay visible in recent windows (spec Phase C).
        # COALESCE guards rows that predate the v105 backfill.
        anchor_col = UsageRepository._anchor_col(filters.get("anchor"))
        where = [f"{anchor_col} >= ?"]
        params: list = [filters["since"]]
        # A closed window, when the caller asks for one. The KPI endpoint
        # makes four separate reads and each opens its own connection, so a
        # session arriving between them landed in the later reads only and
        # the trend stopped summing to the headline above it. Pinning the
        # upper edge once per request makes all four describe the same
        # interval without a shared transaction.
        if filters.get("until") is not None:
            where.append(f"{anchor_col} <= ?")
            params.append(filters["until"])
        if filters.get("username"):
            where.append("username = ?")
            params.append(filters["username"])
        if filters.get("model"):
            where.append("primary_model = ?")
            params.append(filters["model"])
        if filters.get("only_errors"):
            where.append("tool_errors > 0")
        if filters.get("q"):
            where.append("(session_id LIKE ? OR session_file LIKE ?)")
            like = f"%{filters['q']}%"
            params.extend([like, like])
        # A verdict filter needs `session_facets`, which exists only on the
        # Postgres app-state backend (A3). REFUSED here rather than ignored:
        # dropping the term would answer 200 with an unfiltered list that
        # looks filtered, which is the one outcome worse than an error. The
        # API raises the same typed error before it ever gets here, so this
        # is the backstop, not the path.
        if filters.get("outcome") or filters.get("facet_category"):
            raise RequiresPostgresBackend("session outcome filters")
        # `session_annotations` (0138) is Postgres-only for the same reason,
        # and refused here for the same one: a tag filter the backend cannot
        # apply must not come back as an unfiltered list.
        if filters.get("tag") or filters.get("review") or filters.get("rating"):
            raise RequiresPostgresBackend("session annotation filters")
        if filters.get("identity_id"):
            raise RequiresPostgresBackend("session identity filter")
        source = filters.get("source")
        if source == "chat":
            where.append(f"({UsageRepository._CHAT_FILE_PREDICATE})")
        elif source == "cli":
            where.append(f"NOT ({UsageRepository._CHAT_FILE_PREDICATE})")
        elif source == "upload":
            where.append(f"NOT ({UsageRepository._CHAT_FILE_PREDICATE})")
        elif source == "telemetry":
            where.append("1 = 0")
        return " AND ".join(where), params

    # Any surface reporting "tool calls" to a user means ALL agent-initiated
    # calls — native tool_use + MCP tools + subagent dispatches — matching
    # `tool_errors`, which counts `is_error` across every kind. (Slash
    # commands are user-typed, not tool calls.)
    #
    # WHICH expression gives that total depends on who wrote the row:
    # `compute_summary` counted `tool_calls` as native-only until commit
    # 2f1ee29e8 widened it to {tool_use, mcp_call, subagent} and bumped
    # the version — but a second branch bumped 9 -> 10 at the same time for
    # an unrelated change, and the merge that reconciled them (f1dad00e5,
    # "one version bump for two v10s") landed the widened definition at 11.
    # v10 rows therefore exist with EITHER meaning; only v11+ is inclusive. Adding all three double-counts every MCP and
    # subagent call on a row written since. A bump re-processes every
    # session whose file still exists, so reading the version keeps the
    # stragglers right too. Mirrored in the sibling backend.
    _CALLS_NATIVE_ONLY_BELOW = 11
    _CALLS_SUM = (
        f"CASE WHEN COALESCE(processor_version, 0) >= {_CALLS_NATIVE_ONLY_BELOW} "
        "THEN COALESCE(tool_calls, 0) "
        "ELSE COALESCE(tool_calls, 0) + COALESCE(mcp_calls, 0) + COALESCE(subagent_dispatches, 0) END"
    )

    # Every token a session was charged for, in one expression — the four
    # counters the processor records, summed the way the transcript viewer's
    # header sums them. Sortable, unlike the USD cost derived from it:
    # pricing is model-aware and lives in `src/llm_pricing.py`, and restating
    # that price table in SQL to sort on it would be a second definition of
    # what a token costs. Mirrored in the sibling backend.
    _TOKENS_SUM = (
        "COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0) "
        "+ COALESCE(cache_read_tokens, 0) + COALESCE(cache_creation_tokens, 0)"
    )

    # An exported web-chat session is `<user_id>/chat-<chat_id>.jsonl`, and
    # the exporter writes that same id as every turn's `sessionId`
    # (app/chat/session_export.py::messages_to_turns). So the test is the
    # export's SIGNATURE — basename == `chat-<session_id>.jsonl` — not the
    # `chat-` prefix, which is a naming convention masquerading as
    # provenance: the upload API accepts any safe filename, and an analyst
    # who pushed `chat-quarterly-review.jsonl` off a laptop would otherwise
    # be filed under Web chat and have their verdict looked up in the wrong
    # corpus. This is the same test `services/session_processors/facets.py`
    # applies when deciding which driver owns a file. Mirrored in the sibling.
    _CHAT_FILE_PREDICATE = "regexp_replace(session_file, '^.*/', '') = 'chat-' || session_id || '.jsonl'"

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
        # message.usage, but never projected until TCRD-222 (the admin
        # sessions surfaces showed tool calls with no way to answer "what
        # did this session cost").
        "input_tokens",
        "output_tokens",
        "cache_read_tokens",
        "cache_creation_tokens",
    ]

    def sessions_count(self, filters: dict) -> int:
        where_sql, params = self._sessions_where(filters)
        return int(
            self.conn.execute(
                f"SELECT COUNT(*) FROM usage_session_summary WHERE {where_sql}",
                params,
            ).fetchone()[0]
            or 0
        )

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
        col = self._SESSION_SORT_KEYS.get(sort_col, "started_at")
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
            fetched = []
            if value is not None:
                fetched = self._session_rows(
                    f"{where_sql} AND {col} {cmp}= ? AND ({col} {cmp} ? OR session_file > ?)",
                    [*params, value, value, last_file],
                    col=col,
                    order=f"{col} {direction}, session_file",
                    limit=limit + 1,
                )
            if len(fetched) <= limit:
                tail, tail_params = (" AND session_file > ?", [last_file]) if value is None else ("", [])
                fetched += self._session_rows(
                    f"{where_sql} AND {col} IS NULL{tail}",
                    [*params, *tail_params],
                    col=col,
                    order="session_file",
                    limit=limit + 1 - len(fetched),
                )
        page = fetched[:limit]
        next_key = (page[-1][1], page[-1][0]["session_file"]) if len(fetched) > limit else None
        return [row for row, _ in page], next_key

    def _session_rows(
        self, where_sql: str, params: list, *, col: str, order: str, limit: int, offset: int = 0
    ) -> list[tuple[dict, Any]]:
        rows = self.conn.execute(
            f"""SELECT {",".join(self._SESSION_COLS)}, ({self._CALLS_SUM}) AS tool_calls_total, {col} AS sort_value
               FROM usage_session_summary WHERE {where_sql}
               ORDER BY {order}
               LIMIT ? OFFSET ?""",
            [*params, limit, offset],
        ).fetchall()
        # `tool_calls_total` rides along as a DERIVED column — which columns
        # add up to "all tool calls" depends on the row's processor version
        # (see `_CALLS_SUM`), and no client should re-derive that.
        return [(dict(zip([*self._SESSION_COLS, "tool_calls_total"], r[:-1], strict=True)), r[-1]) for r in rows]

    def sessions_kpis(self, filters: dict) -> dict:
        where_sql, params = self._sessions_where(filters)
        row = self.conn.execute(
            f"""SELECT COUNT(*),
                      COUNT(DISTINCT username),
                      SUM(CASE WHEN tool_errors > 0 THEN 1 ELSE 0 END),
                      SUM({self._CALLS_SUM}),
                      SUM(tool_errors)
               FROM usage_session_summary WHERE {where_sql}""",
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
        """Token counters for the filtered window, GROUPED BY model.

        Grouped rather than pooled because the caller turns these into USD,
        and a token does not cost the same on every model: summing the
        window's tokens first and pricing that total once would charge the
        whole window at whichever model the caller happened to pick. The
        grouping is tiny (an instance runs a handful of models) and pricing
        stays where it belongs, in ``src/llm_pricing.py``.

        ``model`` is ``None`` for rows whose ``primary_model`` was never
        recorded — its own group, never folded into a neighbour, so the price
        table's own "unknown model" guardrail is what decides it.

        Each group also reports ``sessions`` and ``measured_sessions`` (those
        with a non-zero token total). Without that count a window whose
        summaries carry no usage yet sums to a perfectly ordinary ``0.0``,
        and the caller cannot tell "spent nothing" from "nothing recorded" —
        the same distinction the per-row projection makes by pricing an
        all-zero row to ``None``.
        """
        where_sql, params = self._sessions_where(filters)
        rows = self.conn.execute(
            f"""SELECT primary_model,
                      SUM(COALESCE(input_tokens, 0)),
                      SUM(COALESCE(output_tokens, 0)),
                      SUM(COALESCE(cache_read_tokens, 0)),
                      SUM(COALESCE(cache_creation_tokens, 0)),
                      COUNT(*),
                      SUM(CASE WHEN ({self._TOKENS_SUM}) > 0 THEN 1 ELSE 0 END)
               FROM usage_session_summary WHERE {where_sql}
               GROUP BY primary_model""",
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

    #: Bucket units the trend accepts. A window of hours needs hourly points
    #: and a year needs weekly ones; the caller picks, and anything else is
    #: refused rather than silently reinterpreted as a day.
    _BUCKET_UNITS = ("hour", "day", "week")

    def sessions_bucketed_series(self, filters: dict, *, unit: str = "day") -> list[dict]:
        """The window's sessions per period, GROUPED BY period and model.

        By model as well as period for the same reason
        `sessions_token_totals_by_model` is: the caller turns tokens into USD,
        and a day that ran two models priced at one rate is wrong by whatever
        the tiers differ by.

        Buckets on the SAME anchor and filters as the listing — a trend drawn
        over a different window than the table under it invites exactly the
        wrong conclusion.

        Truncated with no time-zone conversion, and that is NOT an
        oversight the Postgres sibling fixed: the column here is a naive
        `TIMESTAMP` holding UTC, so `date_trunc` already answers in UTC,
        while `AT TIME ZONE 'UTC'` would INTERPRET the naive value as UTC
        and hand back an aware timestamp in the server's local zone —
        `13:00` becoming `15:00+02:00`. The Postgres column is
        `timestamptz`, where the conversion is needed and goes the other
        way. Both ends therefore return naive UTC, which is what lets the
        API generate the window's empty buckets and have them match.
        """
        if unit not in self._BUCKET_UNITS:
            raise ValueError(f"unit must be one of {self._BUCKET_UNITS}, got {unit!r}")
        where_sql, params = self._sessions_where(filters)
        anchor_col = self._anchor_col(filters.get("anchor"))
        rows = self.conn.execute(
            f"""SELECT date_trunc('{unit}', {anchor_col}) AS bucket,
                      primary_model,
                      COUNT(*),
                      SUM({self._CALLS_SUM}),
                      SUM(COALESCE(tool_errors, 0)),
                      SUM(COALESCE(input_tokens, 0)),
                      SUM(COALESCE(output_tokens, 0)),
                      SUM(COALESCE(cache_read_tokens, 0)),
                      SUM(COALESCE(cache_creation_tokens, 0)),
                      SUM(CASE WHEN ({self._TOKENS_SUM}) > 0 THEN 1 ELSE 0 END)
               FROM usage_session_summary WHERE {where_sql}
               GROUP BY 1, 2 ORDER BY 1""",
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
                # all — a bucket of unprocessed sessions prices to $0, which
                # is a measurement the data does not support.
                "measured_sessions": int(r[9] or 0),
            }
            for r in rows
        ]

    def sessions_priced_token_groups(self, filters: dict, *, unit: str | None = None) -> list[dict]:
        if unit is not None and unit not in self._BUCKET_UNITS:
            raise ValueError(f"unit must be one of {self._BUCKET_UNITS}, got {unit!r}")
        where_sql, params = self._sessions_where(filters)
        if unit is None:
            bucket_expr = "CAST(NULL AS TIMESTAMP)"
        else:
            bucket_expr = f"date_trunc('{unit}', {self._anchor_col(filters.get('anchor'))})"
        rows = self.conn.execute(
            f"""SELECT {bucket_expr} AS bucket,
                      primary_model,
                      SUM(COALESCE(input_tokens, 0)),
                      SUM(COALESCE(output_tokens, 0)),
                      SUM(COALESCE(cache_read_tokens, 0)),
                      SUM(COALESCE(cache_creation_tokens, 0)),
                      SUM(CASE WHEN ({self._TOKENS_SUM}) > 0 THEN 1 ELSE 0 END)
               FROM usage_session_summary WHERE {where_sql}
               GROUP BY 1, 2 ORDER BY 1, 2""",
            params,
        ).fetchall()
        return [
            {
                "bucket": r[0],
                "model": r[1],
                "basis": "primary_model",
                "input_tokens": int(r[2] or 0),
                "output_tokens": int(r[3] or 0),
                "cache_read_tokens": int(r[4] or 0),
                "cache_creation_tokens": int(r[5] or 0),
                "measured_sessions": int(r[6] or 0),
                "long_prompt": dict.fromkeys(
                    ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens"), 0
                ),
            }
            for r in rows
        ]

    def sessions_cost_basis_counts(self, filters: dict, unpriced_models: list[str | None]) -> dict:
        where_sql, params = self._sessions_where(filters)
        named = [m for m in unpriced_models if m is not None]
        terms = ["primary_model IS NULL"] if None in unpriced_models else []
        if named:
            terms.append(f"primary_model IN ({', '.join('?' for _ in named)})")
        if not terms:
            return {"per_model_sessions": 0, "default_priced_sessions": 0}
        row = self.conn.execute(
            f"""SELECT COUNT(*) FROM usage_session_summary
               WHERE {where_sql} AND ({self._TOKENS_SUM}) > 0 AND ({" OR ".join(terms)})""",
            [*params, *named],
        ).fetchone()
        return {"per_model_sessions": 0, "default_priced_sessions": int(row[0] or 0) if row else 0}

    def sessions_model_split(self, session_files: list[str]) -> dict[str, list[dict]]:
        return {}

    def sessions_duration_percentiles(self, filters: dict) -> dict:
        """``{p50, p95}`` of active seconds — ``None`` on an empty window.

        A mean would hide the one four-hour session worth opening behind
        fifty two-minute ones. Zero is not the answer for "no sessions": it
        would read as "every session was instant".
        """
        where_sql, params = self._sessions_where(filters)
        row = self.conn.execute(
            f"""SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY active_seconds),
                      PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY active_seconds)
               FROM usage_session_summary
               WHERE {where_sql} AND active_seconds IS NOT NULL""",
            params,
        ).fetchone()
        p50, p95 = (row or (None, None))[:2]
        return {"p50": float(p50) if p50 is not None else None, "p95": float(p95) if p95 is not None else None}

    def sessions_failing_tools(self, filters: dict, *, limit: int = 5) -> list[dict]:
        """Which tools failed, inside the sessions the listing is showing.

        Scoped by `session_file` against the same filtered set rather than by
        time alone: a window-wide ranking displayed beside a filtered table
        describes a different population than the rows on screen, and the
        reader has no way to tell.
        """
        where_sql, params = self._sessions_where(filters)
        rows = self.conn.execute(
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
               LIMIT ?""",
            params + [limit],
        ).fetchall()
        return [{"tool_name": r[0], "invocations": int(r[1] or 0), "errors": int(r[2] or 0)} for r in rows]

    def session_file_basenames_since(self, since: datetime) -> set[str]:
        """Basenames of ``session_file`` for summaries whose arrival
        (``COALESCE(uploaded_at, started_at)``) is at/after *since* — the
        ingested half of the health pulse's upload reconciliation."""
        rows = self.conn.execute(
            "SELECT session_file FROM usage_session_summary WHERE COALESCE(uploaded_at, started_at) >= ?",
            [since],
        ).fetchall()
        return {r[0].rsplit("/", 1)[-1] for r in rows if r[0]}

    def sessions_facets(self, since: datetime, anchor: str | None = "uploaded") -> dict:
        """Distinct usernames + models + surfaces present in
        usage_session_summary for the window.

        Windowed on the SAME anchor as the listing these dropdowns filter
        (default: arrival). A facet on `started_at` beside a listing on
        arrival drops a value whose sessions are on screen — a chat exported
        today from a month-old conversation vanishes from the Surface
        dropdown while its row is in the table.
        """
        anchor_col = self._anchor_col(anchor)
        users = self.conn.execute(
            "SELECT username, COUNT(*) AS n FROM usage_session_summary "
            f"WHERE {anchor_col} >= ? AND username IS NOT NULL "
            "GROUP BY username ORDER BY n DESC",
            [since],
        ).fetchall()
        models = self.conn.execute(
            "SELECT primary_model, COUNT(*) AS n FROM usage_session_summary "
            f"WHERE {anchor_col} >= ? AND primary_model IS NOT NULL "
            "GROUP BY primary_model ORDER BY n DESC",
            [since],
        ).fetchall()
        sources = self.conn.execute(
            f"SELECT CASE WHEN {self._CHAT_FILE_PREDICATE} THEN 'chat' ELSE 'cli' END AS src, "
            "COUNT(*) AS n FROM usage_session_summary "
            f"WHERE {anchor_col} >= ? GROUP BY src ORDER BY n DESC",
            [since],
        ).fetchall()
        return {
            "users": [{"value": r[0], "count": r[1]} for r in users],
            "models": [{"value": r[0], "count": r[1]} for r in models],
            "sources": [{"value": r[0], "count": r[1]} for r in sources],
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
            # Resolved users.id (v45) — lets the transcript viewer link into
            # /admin/activity?user_id=… for the same person. NULL for
            # orphaned/deleted users; the UI omits the link then.
            "user_id",
        )
        row = self.conn.execute(
            "SELECT session_id, started_at, ended_at, active_seconds, wall_seconds, "
            "user_messages, assistant_messages, tool_calls, tool_errors, "
            "mcp_calls, subagent_dispatches, "
            "primary_model, input_tokens, output_tokens, cache_read_tokens, "
            "cache_creation_tokens, user_id FROM usage_session_summary WHERE session_file = ?",
            [session_file],
        ).fetchone()
        if row is None:
            return None
        return dict(zip(_KEYS, row))

    def list_sessions_for_user_admin(self, *, user_id: str, username: str) -> list[dict]:
        """Admin per-user session list (11 cols). Matches on user_id OR username
        so both ingestion paths + pre-v45 rows surface. Source:
        app/api/admin_user_sessions.py list_user_sessions."""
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
        rows = self.conn.execute(
            """
            SELECT
                session_file, session_id, started_at, ended_at,
                active_seconds, wall_seconds,
                tool_calls, tool_errors, mcp_calls, subagent_dispatches,
                primary_model
            FROM usage_session_summary
            WHERE user_id = ? OR username = ?
            ORDER BY started_at DESC NULLS LAST
            """,
            [user_id, username],
        ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    def list_sessions_for_user_self(self, user_id: str) -> list[dict]:
        """Self per-user session list (16 cols). Filters on ``user_id`` — the
        account id the pipeline writes alongside the row (runner.py), NOT the
        ``username`` column, which since v60 holds the display email. KEPT
        SEPARATE from the admin variant. Source: app/api/me_stats.py
        list_self_sessions.

        Legacy rows written before v45 have no ``user_id`` and therefore do
        not surface in self-views; they remain reachable through the admin
        variant, which also matches on ``username``. No backfill."""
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
        rows = self.conn.execute(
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
            WHERE user_id = ?
            ORDER BY started_at DESC NULLS LAST
            """,
            [user_id],
        ).fetchall()
        return [dict(zip(cols, r)) for r in rows]

    # ------------------------------------------------------------------
    # per-user token breakdown reads (DuckDB).  Source: me_stats.get_tokens.
    # Keyed on ``user_id`` (see list_sessions_for_user_self).
    # ------------------------------------------------------------------

    def tokens_top_sessions(self, user_id: str, limit: int = 10, since: datetime | None = None) -> list[dict]:
        where = ["user_id = ?"]
        params: list = [user_id]
        if since is not None:
            where.append("(started_at >= ? OR ended_at >= ?)")
            params.extend([since, since])
        params.append(limit)
        rows = self.conn.execute(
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
            LIMIT ?
            """,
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
    # adoption dashboard reads (DuckDB).  Mirrored in UsagePgRepository.
    #
    # Time / sessions / tokens / prompts / skill_invocations are read
    # from usage_session_summary (bucketed on started_at); distinct
    # users-per-day and skill *events* come from usage_events (bucketed
    # on occurred_at). User identity is COALESCE(user_id, username)
    # everywhere so a person appearing under both keys counts once.
    # Seconds stay raw ints here; the API layer converts to hours.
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
        s = self.conn.execute(
            f"""SELECT COALESCE(SUM(active_seconds), 0),
                       COALESCE(SUM(wall_seconds), 0),
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM(skill_invocations), 0),
                       COALESCE(SUM({self._TOKEN_SUM}), 0),
                       COALESCE(SUM({self._CALLS_SUM}), 0),
                       COALESCE(SUM(tool_errors), 0),
                       COUNT(DISTINCT COALESCE(user_id, username))
                  FROM usage_session_summary
                 WHERE started_at >= ?
                   AND {self.REAL_SESSION_PREDICATE}""",
            [since],
        ).fetchone()
        dskills = self.conn.execute(
            "SELECT COUNT(DISTINCT skill_name) FROM usage_events WHERE occurred_at >= ? AND skill_name IS NOT NULL",
            [since],
        ).fetchone()[0]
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
        rows = self.conn.execute(
            f"""SELECT CAST(started_at AS DATE) AS day,
                       COALESCE(SUM(active_seconds), 0),
                       COALESCE(SUM(wall_seconds), 0),
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM({self._TOKEN_SUM}), 0),
                       COALESCE(SUM({self._CALLS_SUM}), 0),
                       COALESCE(SUM(user_messages) FILTER (WHERE user_id IS NULL), 0),
                       COALESCE(SUM({self._TOKEN_SUM}) FILTER (WHERE user_id IS NULL), 0)
                  FROM usage_session_summary
                  WHERE CAST(started_at AS DATE) >= ?
                    AND {self.REAL_SESSION_PREDICATE}
                  GROUP BY day ORDER BY day""",
            [start_date],
        ).fetchall()
        return _sessions_series(rows)

    def adoption_events_series(self, start_date: date) -> dict[date, dict]:
        rows = self.conn.execute(
            """SELECT CAST(occurred_at AS DATE) AS day,
                      COUNT(DISTINCT COALESCE(user_id, username)),
                      SUM(CASE WHEN skill_name IS NOT NULL THEN 1 ELSE 0 END)
                 FROM usage_events
                 WHERE CAST(occurred_at AS DATE) >= ?
                 GROUP BY day ORDER BY day""",
            [start_date],
        ).fetchall()
        return {r[0]: {"active_users": int(r[1] or 0), "skill_events": int(r[2] or 0)} for r in rows}

    def adoption_top_users(self, since: datetime, limit: int = 10, q: str | None = None) -> list[dict]:
        where = ["started_at >= ?", self.REAL_SESSION_PREDICATE]
        params: list = [since]
        if q:
            where.append("(username LIKE ? OR user_id LIKE ?)")
            like = f"%{q}%"
            params.extend([like, like])
        params.append(limit)
        rows = self.conn.execute(
            f"""SELECT MAX(user_id), MAX(username),
                       COALESCE(SUM(active_seconds), 0) AS total_active,
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM({self._TOKEN_SUM}), 0),
                       MAX(ended_at)
                  FROM usage_session_summary
                  WHERE {" AND ".join(where)}
                  GROUP BY COALESCE(user_id, username)
                  ORDER BY total_active DESC LIMIT ?""",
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
        rows = self.conn.execute(
            f"""SELECT MAX(user_id), MAX(username), CAST(started_at AS DATE) AS day,
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM(input_tokens), 0),
                       COALESCE(SUM(output_tokens), 0),
                       COALESCE(SUM(cache_read_tokens), 0),
                       COALESCE(SUM(cache_creation_tokens), 0)
                  FROM usage_session_summary
                  WHERE started_at >= $since AND started_at < $until_end AND {self.REAL_SESSION_PREDICATE}
                  GROUP BY COALESCE(user_id, username), day""",
            {"since": since, "until_end": _until_end(until)},
        ).fetchall()
        return _session_day_rows(rows)

    def adoption_top_skills(self, since: datetime, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            """SELECT skill_name, COUNT(*) AS n,
                      COUNT(DISTINCT COALESCE(user_id, username)) AS users
                 FROM usage_events
                 WHERE occurred_at >= ? AND skill_name IS NOT NULL
                 GROUP BY skill_name ORDER BY n DESC LIMIT ?""",
            [since, limit],
        ).fetchall()
        return [{"skill_name": r[0], "invocations": int(r[1]), "distinct_users": int(r[2])} for r in rows]

    def activity_top_skills(self, since: datetime, limit: int = 10, *, min_users: int) -> list[dict]:
        rows = self.conn.execute(
            """SELECT skill_name, COUNT(*) AS n,
                      COUNT(DISTINCT user_id) AS users,
                      COUNT(DISTINCT CASE WHEN source IN ('curated', 'flea')
                                          THEN source || ':' || COALESCE(ref_id, '') END),
                      MIN(CASE WHEN source IN ('curated', 'flea') THEN source END),
                      MIN(CASE WHEN source IN ('curated', 'flea') THEN COALESCE(ref_id, '') END)
                 FROM usage_events
                 WHERE occurred_at >= ? AND skill_name IS NOT NULL
                 GROUP BY skill_name
                 HAVING COUNT(DISTINCT user_id) >= ?
                 ORDER BY n DESC, skill_name LIMIT ?""",
            [since, min_users, limit],
        ).fetchall()
        return [_top_skill_row(r) for r in rows]

    # ── per-user variants (one user_id + legacy username) ──────────────

    _ADOPTION_USER_MATCH = "(user_id = ? OR (user_id IS NULL AND username = NULLIF(?, '')))"

    def adoption_user_kpis(self, since: datetime, user_id: str, username: str) -> dict:
        s = self.conn.execute(
            f"""SELECT COALESCE(SUM(active_seconds), 0),
                       COALESCE(SUM(wall_seconds), 0),
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM({self._TOKEN_SUM}), 0),
                       COALESCE(SUM({self._CALLS_SUM}), 0),
                       COALESCE(SUM(tool_errors), 0),
                       MAX(ended_at)
                  FROM usage_session_summary
                  WHERE started_at >= ? AND {self._ADOPTION_USER_MATCH}
                    AND {self.REAL_SESSION_PREDICATE}""",
            [since, user_id, username],
        ).fetchone()
        e = self.conn.execute(
            f"""SELECT COUNT(DISTINCT tool_name),
                      COUNT(DISTINCT skill_name),
                      COUNT(DISTINCT CAST(occurred_at AS DATE))
                 FROM usage_events
                 WHERE occurred_at >= ? AND {self._ADOPTION_USER_MATCH}""",
            [since, user_id, username],
        ).fetchone()
        # The per-user MODEL BREAKDOWN is deliberately NOT filtered: it answers
        # "which models did this user's sessions run on", and `<synthetic>`
        # showing up there is how you diagnose the artifact. Same rule as the
        # sessions browser — headline KPIs filter, diagnostic breakdowns do not.
        models = self.conn.execute(
            f"""SELECT primary_model, COUNT(*) AS n
                 FROM usage_session_summary
                 WHERE started_at >= ? AND {self._ADOPTION_USER_MATCH}
                   AND primary_model IS NOT NULL
                 GROUP BY primary_model ORDER BY n DESC""",
            [since, user_id, username],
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
        rows = self.conn.execute(
            f"""SELECT CAST(started_at AS DATE) AS day,
                       COALESCE(SUM(active_seconds), 0),
                       COALESCE(SUM(wall_seconds), 0),
                       COUNT(*),
                       COALESCE(SUM(user_messages), 0),
                       COALESCE(SUM({self._TOKEN_SUM}), 0),
                       COALESCE(SUM({self._CALLS_SUM}), 0),
                       COALESCE(SUM(user_messages) FILTER (WHERE user_id IS NULL), 0),
                       COALESCE(SUM({self._TOKEN_SUM}) FILTER (WHERE user_id IS NULL), 0)
                  FROM usage_session_summary
                  WHERE CAST(started_at AS DATE) >= ?
                    AND {self._ADOPTION_USER_MATCH}
                    AND {self.REAL_SESSION_PREDICATE}
                  GROUP BY day ORDER BY day""",
            [start_date, user_id, username],
        ).fetchall()
        return _sessions_series(rows)

    def adoption_user_events_series(self, start_date: date, user_id: str, username: str) -> dict[date, dict]:
        rows = self.conn.execute(
            f"""SELECT CAST(occurred_at AS DATE) AS day,
                      SUM(CASE WHEN skill_name IS NOT NULL THEN 1 ELSE 0 END)
                 FROM usage_events
                 WHERE CAST(occurred_at AS DATE) >= ?
                   AND {self._ADOPTION_USER_MATCH}
                 GROUP BY day ORDER BY day""",
            [start_date, user_id, username],
        ).fetchall()
        return {r[0]: {"skill_events": int(r[1] or 0)} for r in rows}

    def adoption_user_top_skills(self, since: datetime, user_id: str, username: str, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            f"""SELECT skill_name, COUNT(*) AS n
                 FROM usage_events
                 WHERE occurred_at >= ? AND {self._ADOPTION_USER_MATCH}
                   AND skill_name IS NOT NULL
                 GROUP BY skill_name ORDER BY n DESC LIMIT ?""",
            [since, user_id, username, limit],
        ).fetchall()
        return [{"skill_name": r[0], "invocations": int(r[1])} for r in rows]

    def adoption_user_top_tools(self, since: datetime, user_id: str, username: str, limit: int = 10) -> list[dict]:
        rows = self.conn.execute(
            f"""SELECT tool_name, COUNT(*) AS n
                 FROM usage_events
                 WHERE occurred_at >= ? AND {self._ADOPTION_USER_MATCH}
                   AND tool_name IS NOT NULL
                 GROUP BY tool_name ORDER BY n DESC, tool_name LIMIT ?""",
            [since, user_id, username, limit],
        ).fetchall()
        return [{"tool_name": r[0], "invocations": int(r[1])} for r in rows]

    # ------------------------------------------------------------------
    # write methods
    # ------------------------------------------------------------------

    def upsert_events(self, rows: list[dict], *, processor_version: int) -> int:
        """INSERT OR IGNORE keyed by event id. Returns number of input rows passed (not new inserts;
        DuckDB returns rowcount=-1 for INSERT OR IGNORE so we cannot cheaply count new vs duplicate).
        """
        if not rows:
            return 0
        cols = [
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
        placeholders = ",".join("?" for _ in cols)
        sql = f"INSERT OR IGNORE INTO usage_events ({','.join(cols)}) VALUES ({placeholders})"
        self.conn.executemany(
            sql, [[r.get(c) if c != "processor_version" else processor_version for c in cols] for r in rows]
        )
        return len(rows)

    def replace_session_events(self, session_file: str, rows: list[dict], *, processor_version: int) -> int:
        self.conn.execute("DROP TABLE IF EXISTS _usage_fresh_events")
        self.conn.execute(
            "CREATE TEMP TABLE _usage_fresh_events "
            "(id VARCHAR, source VARCHAR, ref_id VARCHAR, processor_version INTEGER, is_error BOOLEAN)"
        )
        try:
            if rows:
                self.conn.executemany(
                    "INSERT INTO _usage_fresh_events VALUES (?, ?, ?, ?, ?)",
                    [
                        [r.get("id"), r.get("source"), r.get("ref_id"), processor_version, bool(r.get("is_error"))]
                        for r in rows
                    ],
                )
            self.conn.execute(
                """
                DELETE FROM usage_events
                WHERE session_file = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM _usage_fresh_events f
                      WHERE f.id = usage_events.id
                        AND f.source IS NOT DISTINCT FROM usage_events.source
                        AND f.ref_id IS NOT DISTINCT FROM usage_events.ref_id
                        AND f.processor_version = usage_events.processor_version
                  )
                """,
                [session_file],
            )
            self.conn.execute(
                """
                UPDATE usage_events SET is_error = f.is_error
                FROM _usage_fresh_events f
                WHERE usage_events.id = f.id
                  AND usage_events.session_file = ?
                  AND usage_events.is_error IS DISTINCT FROM f.is_error
                """,
                [session_file],
            )
        finally:
            self.conn.execute("DROP TABLE IF EXISTS _usage_fresh_events")
        return self.upsert_events(rows, processor_version=processor_version)

    def upsert_summary(self, summary: dict, *, processor_version: int) -> None:
        """Upsert on session_file PK.

        INCIDENT 2026-07-17: ``INSERT OR REPLACE`` deterministically hit the
        same DuckDB 1.5.4 PRIMARY KEY index assertion as the DELETE-then-
        bulk-INSERT rollup producers fixed in #909 (`INSERT OR REPLACE`
        deletes-then-inserts the conflicting row internally — the same
        crash trigger) — twice, on two different session_file keys, ~24h
        apart, taking down the whole app process both times. Switched to
        `INSERT ... ON CONFLICT DO UPDATE`, which updates the existing row
        in place instead of deleting it.

        INCIDENT 2026-07-20: ``usage_session_summary`` carried 3 non-unique
        secondary ART indexes (on ``username``, ``started_at`` and
        ``user_id``). The DO UPDATE SET below refreshes those columns on
        every ~10-minute re-process tick; updating an ART-indexed column
        runs as delete-old-entry + insert-new-entry, and a single corrupt
        index entry turned that delete into a FATAL, connection-
        invalidating error that recurred each tick. The fix drops those 3
        indexes (v95, see ``src/db.py::_v94_to_v95``): updating an
        *unindexed* column is a plain in-place write with no ART
        maintenance, so the DO UPDATE keeps refreshing all columns —
        including the late-resolution backfill of ``user_id``/``username``
        for a session first processed before its user account existed. Do
        NOT re-add secondary indexes on ``username``/``started_at``/
        ``user_id`` — that index maintenance on update is what made the
        rewrite fatal.
        """
        self.conn.execute(
            """
            INSERT INTO usage_session_summary
                (session_file, session_id, username, started_at, ended_at,
                 active_seconds, wall_seconds, user_messages, assistant_messages,
                 tool_calls, tool_errors, skill_invocations, subagent_dispatches,
                 mcp_calls, slash_commands, distinct_tools, distinct_skills,
                 primary_model, input_tokens, output_tokens, cache_read_tokens,
                 cache_creation_tokens, processor_version, user_id, uploaded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, COALESCE(?, current_timestamp))
            ON CONFLICT (session_file) DO UPDATE SET
                session_id = EXCLUDED.session_id,
                username = EXCLUDED.username,
                started_at = EXCLUDED.started_at,
                ended_at = EXCLUDED.ended_at,
                active_seconds = EXCLUDED.active_seconds,
                wall_seconds = EXCLUDED.wall_seconds,
                user_messages = EXCLUDED.user_messages,
                assistant_messages = EXCLUDED.assistant_messages,
                tool_calls = EXCLUDED.tool_calls,
                tool_errors = EXCLUDED.tool_errors,
                skill_invocations = EXCLUDED.skill_invocations,
                subagent_dispatches = EXCLUDED.subagent_dispatches,
                mcp_calls = EXCLUDED.mcp_calls,
                slash_commands = EXCLUDED.slash_commands,
                distinct_tools = EXCLUDED.distinct_tools,
                distinct_skills = EXCLUDED.distinct_skills,
                primary_model = EXCLUDED.primary_model,
                input_tokens = EXCLUDED.input_tokens,
                output_tokens = EXCLUDED.output_tokens,
                cache_read_tokens = EXCLUDED.cache_read_tokens,
                cache_creation_tokens = EXCLUDED.cache_creation_tokens,
                processor_version = EXCLUDED.processor_version,
                -- first arrival wins: keep the original ingest stamp on
                -- re-process ticks (anchor semantics, spec Phase C)
                uploaded_at = COALESCE(usage_session_summary.uploaded_at, EXCLUDED.uploaded_at),
                user_id = EXCLUDED.user_id
            """,
            [
                summary["session_file"],
                summary.get("session_id", ""),
                summary["username"],
                summary.get("started_at"),
                summary.get("ended_at"),
                summary.get("active_seconds", 0),
                summary.get("wall_seconds", 0),
                summary.get("user_messages", 0),
                summary.get("assistant_messages", 0),
                summary.get("tool_calls", 0),
                summary.get("tool_errors", 0),
                summary.get("skill_invocations", 0),
                summary.get("subagent_dispatches", 0),
                summary.get("mcp_calls", 0),
                summary.get("slash_commands", 0),
                summary.get("distinct_tools", 0),
                summary.get("distinct_skills", 0),
                summary.get("primary_model"),
                summary.get("input_tokens", 0),
                summary.get("output_tokens", 0),
                summary.get("cache_read_tokens", 0),
                summary.get("cache_creation_tokens", 0),
                processor_version,
                summary.get("user_id"),
                summary.get("uploaded_at"),
            ],
        )

    def purge_for_session(self, session_file: str) -> int:
        """DELETE events + summary for one session — used on reprocess."""
        events = self.conn.execute(
            "DELETE FROM usage_events WHERE session_file = ? RETURNING 1", [session_file]
        ).fetchall()
        self.conn.execute("DELETE FROM usage_session_summary WHERE session_file = ?", [session_file])
        return len(events)

    def session_keys_for_user(self, user_id: str, dir_names: Sequence[str] = ()) -> list[tuple[str, str]]:
        prefixes = [f"{name}/" for name in dir_names if name]
        where = ["user_id = ?"] + ["starts_with(session_file, ?)" for _ in prefixes]
        rows = self.conn.execute(
            f"SELECT session_file, session_id FROM usage_session_summary WHERE {' OR '.join(where)} "
            "ORDER BY session_file",
            [user_id, *prefixes],
        ).fetchall()
        return [(r[0], r[1]) for r in rows]

    def session_ids_claimed_by_other_files(self, session_ids: Sequence[str], session_files: Sequence[str]) -> set[str]:
        ids = [i for i in dict.fromkeys(session_ids) if i]
        if not ids:
            return set()
        files = list(dict.fromkeys(session_files))
        sql = (
            f"SELECT DISTINCT session_id FROM usage_session_summary WHERE session_id IN ({','.join('?' for _ in ids)})"
        )
        if files:
            sql += f" AND session_file NOT IN ({','.join('?' for _ in files)})"
        return {r[0] for r in self.conn.execute(sql, [*ids, *files]).fetchall()}

    def purge_for_user(self, user_id: str) -> int:
        events = self.conn.execute("DELETE FROM usage_events WHERE user_id = ? RETURNING 1", [user_id]).fetchall()
        self.conn.execute("DELETE FROM usage_session_summary WHERE user_id = ?", [user_id])
        return len(events)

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

        ``event_id`` makes the write idempotent: a caller that derives it
        from the event's own identity (user, session, turn, item) can emit
        on every render and still get ONE row — the duplicate is ignored on
        the primary key, never counted twice (spec 2026-09-16 §1.3).

        v49 unified-stack telemetry — Section 9.2 of the design spec. Reuses
        the existing usage_events table for ``stack.subscribe``,
        ``memory.dismiss``, ``data_package.view`` etc. so /admin/telemetry can
        slice them through the existing summary tools.

        Conventions:
          - ``event_type``   → goes in the column of the same name (e.g.
            ``stack.subscribe``); dotted namespacing is intentional so admins
            can prefix-filter.
          - ``source='server'`` distinguishes these from CC-session events.
          - ``session_id`` / ``session_file`` are server-synthetic UUIDs so
            the NOT NULL constraints stay satisfied. Telemetry consumers
            should key on ``user_id`` + ``event_type``, not session.
          - ``props`` is serialized into ``friction_tags`` (JSON column we
            piggyback for arbitrary event payload — the rename is tracked in
            spec Section 9 as a follow-up).
        """
        event_id = event_id or str(uuid.uuid4())
        now = datetime.now(UTC)
        self.conn.execute(
            """INSERT OR IGNORE INTO usage_events
               (id, session_id, session_file, username, event_type,
                is_error, source, occurred_at, processor_version,
                friction_tags, user_id)
               VALUES (?, ?, ?, ?, ?, FALSE, 'server', ?, 1, ?, ?)""",
            [
                event_id,
                f"server-{event_id[:8]}",
                f"server/{event_type}.jsonl",
                username or (user_id or "anonymous"),
                event_type,
                now,
                json.dumps(props) if props else None,
                user_id,
            ],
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
        """Server-emitted events of one type since ``since``, oldest first.
        ``props`` is the decoded ``friction_tags`` payload ``emit_server_event``
        wrote (``{}`` when NULL). ``after`` is the ``(occurred_at, id)`` of the
        last row already read — the keyset cursor ``src.usage_events.
        iter_server_events`` walks a window with, so a caller never sees only
        the OLDEST ``limit`` rows of a larger window. Mirrors
        ``UsagePgRepository.list_server_events``."""
        sql = """SELECT id, user_id, username, occurred_at, friction_tags
               FROM usage_events
               WHERE event_type = ? AND source = 'server' AND occurred_at >= ?"""
        params: list = [event_type, since]
        if after is not None:
            sql += " AND (occurred_at, id) > (?, ?)"
            params += [after[0], after[1]]
        sql += " ORDER BY occurred_at ASC, id ASC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()
        return [
            {
                "id": r[0],
                "user_id": r[1],
                "username": r[2],
                "occurred_at": r[3],
                "props": _decode_props(r[4]),
            }
            for r in rows
        ]

    def get_server_event(self, event_id: str) -> dict | None:
        """One server-emitted event by id — the read behind an idempotent
        ``event_id`` (see ``emit_server_event``): a caller that derived the id
        can check what was recorded without walking a window. Same row shape
        as ``list_server_events``. Mirrors ``UsagePgRepository.get_server_event``."""
        if not event_id:
            return None
        r = self.conn.execute(
            """SELECT id, user_id, username, occurred_at, friction_tags
               FROM usage_events WHERE id = ? AND source = 'server'""",
            [event_id],
        ).fetchone()
        if r is None:
            return None
        return {"id": r[0], "user_id": r[1], "username": r[2], "occurred_at": r[3], "props": _decode_props(r[4])}

    def delete_older_than(self, days: int, *, limit: int | None = None) -> int:
        """Retention prune — DELETE events older than now - days.

        ``limit`` bounds how many rows this ONE call deletes, oldest first (``None`` = every
        expired row). Callers on this backend pass one because duckdb 1.5.2 aborts the whole
        process at the next checkpoint when a single DELETE (nearly) empties a large
        ``usage_events`` table (six secondary indexes; measured: leaving 0 or 1 of 300,000 rows
        crashed 3 of 3, leaving 100 or more did not, and emptying a table of up to 150,000 rows
        did not), so a bounded call keeps a big backlog off that path and the backlog drains
        over successive calls. Postgres has no such limit.
        """
        if limit is not None and limit < 1:
            raise ValueError("limit must be at least 1, or None for no limit")
        # DuckDB DELETE without RETURNING reports rowcount = -1, so count the
        # RETURNING rows instead (matches reset_all / the other delete methods).
        if limit is None:
            rows = self.conn.execute(
                """
                DELETE FROM usage_events
                WHERE occurred_at < (CURRENT_TIMESTAMP - INTERVAL (?) DAY)
                RETURNING 1
                """,
                [days],
            ).fetchall()
        else:
            rows = self.conn.execute(
                """
                DELETE FROM usage_events
                WHERE id IN (
                    SELECT id FROM usage_events
                    WHERE occurred_at < (CURRENT_TIMESTAMP - INTERVAL (?) DAY)
                    ORDER BY occurred_at, id
                    LIMIT ?
                )
                RETURNING 1
                """,
                [days, limit],
            ).fetchall()
        return len(rows)

    def count_events(self) -> int:
        """Total usage_events row count."""
        return int(self.conn.execute("SELECT COUNT(*) FROM usage_events").fetchone()[0] or 0)

    _EVENTS_RESET_BATCH_SIZE = 50_000

    def reset_all(self, *, clear_processors: list[str] | None = None) -> dict[str, int]:
        out: dict[str, int] = {}

        events_deleted = 0
        while True:
            deleted = self.conn.execute(
                "DELETE FROM usage_events WHERE id IN (SELECT id FROM usage_events LIMIT ?) RETURNING 1",
                [self._EVENTS_RESET_BATCH_SIZE],
            ).fetchall()
            n = len(deleted)
            events_deleted += n
            if n == 0:
                break
            try:
                self.conn.cursor().execute("CHECKPOINT")
            except Exception as exc:
                logger.warning("reset_all: CHECKPOINT refused mid-batch (%s); continuing", exc)
        out["events"] = events_deleted

        self.conn.execute("BEGIN")
        try:
            if clear_processors:
                placeholders = ",".join("?" for _ in clear_processors)
                state_deleted = self.conn.execute(
                    f"DELETE FROM session_processor_state WHERE processor_name IN ({placeholders}) RETURNING 1",
                    list(clear_processors),
                ).fetchall()
                out["state_rows"] = len(state_deleted)
            for key, table in (
                ("session_summary", "usage_session_summary"),
                ("tool_daily", "usage_tool_daily"),
                ("marketplace_item_daily", "usage_marketplace_item_daily"),
                ("marketplace_item_window", "usage_marketplace_item_window"),
            ):
                deleted = self.conn.execute(f"DELETE FROM {table} RETURNING 1").fetchall()
                out[key] = len(deleted)
        except Exception:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")
        return out

    # ------------------------------------------------------------------
    # marketplace usage rollup producer (#728).  Mirrored in UsagePgRepository.
    #
    # Rebuilds usage_tool_daily (legacy) + usage_marketplace_item_daily +
    # usage_marketplace_item_window from usage_events. ``since_day=None``
    # means a FULL rebuild (covers every day with data, not just a rolling
    # window) — callers wanting the cheap incremental refresh pass an
    # explicit cutoff (e.g. today - 7 days, the scheduler-tick behaviour).
    # Attribution (`_attribute_event`) and aggregation (`_aggregate_events`)
    # are pure-Python and shared with the PG sibling via
    # ``services.session_processors.usage_lib`` — only the SQL differs
    # per backend.
    # ------------------------------------------------------------------

    def _curated_flea_lookup(self) -> tuple[set, dict, set]:
        curated_plugins = {r[0] for r in self.conn.execute("SELECT DISTINCT name FROM marketplace_plugins").fetchall()}
        flea_entities = {
            r[0]: r[1]
            for r in self.conn.execute(
                "SELECT synthetic_name, type FROM store_entities WHERE visibility_status='approved'"
            ).fetchall()
        }
        flea_plugins = {synthetic for synthetic, ent_type in flea_entities.items() if ent_type == "plugin"}
        return curated_plugins, flea_entities, flea_plugins

    def _bare_name_index(self) -> BareNameIndex | None:
        try:
            curated = [
                (r[0], r[1], r[2])
                for r in self.conn.execute("SELECT marketplace_id, name, raw FROM marketplace_plugins").fetchall()
            ]
            flea = [
                (r[0], r[1], r[2])
                for r in self.conn.execute(
                    "SELECT id, synthetic_name, type FROM store_entities WHERE visibility_status='approved'"
                ).fetchall()
            ]
        except Exception:
            logger.warning("usage rollup: marketplace registry unreadable, bare names stay unattributed", exc_info=True)
            return None
        return load_bare_name_index(curated, flea)

    def _attribution_upgrade_due(self) -> bool:
        row = self.conn.execute(
            "SELECT items_extracted FROM session_processor_state WHERE processor_name = ? AND session_file = '__rollup__'",
            [_MARKETPLACE_ATTRIBUTION_TRACKER],
        ).fetchone()
        return row is None or row[0] is None or row[0] < MARKETPLACE_ATTRIBUTION_VERSION

    def _mark_attribution_upgraded(self) -> None:
        self.conn.execute(
            """
            INSERT INTO session_processor_state
                (processor_name, session_file, username, processed_at, items_extracted)
            VALUES (?, '__rollup__', 'system', ?, ?)
            ON CONFLICT (processor_name, session_file) DO UPDATE SET
                processed_at = EXCLUDED.processed_at,
                items_extracted = EXCLUDED.items_extracted
            """,
            [_MARKETPLACE_ATTRIBUTION_TRACKER, datetime.now(UTC), MARKETPLACE_ATTRIBUTION_VERSION],
        )

    def _last_30d_due(self) -> bool:
        row = self.conn.execute(
            "SELECT processed_at FROM session_processor_state WHERE processor_name = ? AND session_file = '__rollup__'",
            [_MARKETPLACE_30D_TRACKER],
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

    def _mark_last_30d_refreshed(self) -> None:
        # Pass the timestamp explicitly — DuckDB parses bare current_timestamp
        # in an ON CONFLICT … DO UPDATE SET clause as a column name on the
        # right-hand side, then can't bind it.
        now = datetime.now(UTC)
        self.conn.execute(
            """
            INSERT INTO session_processor_state
                (processor_name, session_file, username, processed_at, items_extracted)
            VALUES (?, '__rollup__', 'system', ?, 0)
            ON CONFLICT (processor_name, session_file) DO UPDATE SET
                processed_at = EXCLUDED.processed_at
            """,
            [_MARKETPLACE_30D_TRACKER, now],
        )

    def _delete_stale_by_anti_join(
        self,
        *,
        table: str,
        column_defs: str,
        key_columns: str,
        where_clause: str,
        where_params: list,
        fresh_keys: list,
    ) -> None:
        """Anti-join DELETE of ``table`` rows whose key isn't in ``fresh_keys``.

        Loads ``fresh_keys`` into a temp table via `executemany` instead of
        inlining them as a `(VALUES ...)` literal — a full rebuild
        (``since_day=None``) can produce tens of thousands of keys, and
        inlining that many bound parameters into one SQL statement risks a
        very large query text / parameter vector. The temp table scales to
        any key count via DuckDB's normal bulk-insert path.
        """
        self.conn.execute("DROP TABLE IF EXISTS _rollup_fresh_keys")
        self.conn.execute(f"CREATE TEMP TABLE _rollup_fresh_keys ({column_defs})")
        if fresh_keys:
            placeholders = ", ".join("?" for _ in key_columns.split(", "))
            self.conn.executemany(f"INSERT INTO _rollup_fresh_keys VALUES ({placeholders})", fresh_keys)
        self.conn.execute(
            f"""
            DELETE FROM {table}
            WHERE {where_clause}
              AND ({key_columns}) NOT IN (SELECT {key_columns} FROM _rollup_fresh_keys)
            """,
            where_params,
        )
        self.conn.execute("DROP TABLE _rollup_fresh_keys")

    def _rebuild_window(
        self,
        period_label: str,
        cutoff_day,
        curated_plugins: set,
        flea_entities: dict,
        flea_plugins: set,
        bare_index: BareNameIndex | None = None,
    ) -> None:
        events = self.conn.execute(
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
            WHERE CAST(occurred_at AS DATE) >= ?
              AND (skill_name IS NOT NULL OR subagent_type IS NOT NULL OR command_name IS NOT NULL)
            GROUP BY 1, user_id, skill_name, subagent_type, command_name, event_type
            """,
            [cutoff_day],
        ).fetchall()
        buckets = _aggregate_events(
            events, curated_plugins, flea_entities, flea_plugins, group_by_day=False, bare_index=bare_index
        )
        # DuckDB 1.5.4: a DELETE of the whole period_label followed by a bulk
        # re-INSERT of overlapping keys in the same transaction can hit an
        # internal PRIMARY KEY index assertion (duplicate-key false positive)
        # that aborts the process uncatchably. INSERT ... ON CONFLICT DO
        # UPDATE never deletes the row, so it never hits that path. Stale
        # keys (no longer present in `buckets`) are removed via an anti-join
        # against the fresh key set, never a key about to be upserted, so
        # this can't delete-then-reinsert the same key either.
        if buckets:
            fresh_keys = list(buckets.keys())  # (source, type_, parent, name)
            self._delete_stale_by_anti_join(
                table="usage_marketplace_item_window",
                column_defs="source VARCHAR, type VARCHAR, parent_plugin VARCHAR, name VARCHAR",
                key_columns="source, type, parent_plugin, name",
                where_clause="period_label = ?",
                where_params=[period_label],
                fresh_keys=fresh_keys,
            )
            self.conn.executemany(
                """
                INSERT INTO usage_marketplace_item_window
                    (period_label, source, type, parent_plugin, name, invocations, distinct_users)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (period_label, source, type, parent_plugin, name) DO UPDATE SET
                    invocations = EXCLUDED.invocations,
                    distinct_users = EXCLUDED.distinct_users,
                    refreshed_at = now()
                """,
                [
                    (period_label, source, type_, parent, name, v["count"], len(v["users"]))
                    for (source, type_, parent, name), v in buckets.items()
                ],
            )
        else:
            self.conn.execute(
                "DELETE FROM usage_marketplace_item_window WHERE period_label = ?",
                [period_label],
            )

    def rebuild_rollups(
        self, *, since_day: date | None = None, force_30d: bool = False, upgrade_attribution: bool = False
    ) -> None:
        """Rebuild marketplace + legacy tool rollups from usage_events.

        ``since_day=None`` triggers a FULL rebuild: the effective cutoff
        becomes the earliest day present in ``usage_events`` (or today, if
        the table is empty), so every historical day's fact row is
        refreshed — not just the last 7 days. Callers driving the
        steady-state scheduler tick pass an explicit ``since_day`` (today -
        7 days) to keep the cheap incremental behaviour.

        All updates run in a single transaction so a partial failure never
        leaves the rollup set inconsistent.
        """
        bare_index = self._bare_name_index()
        try:
            # The PG sibling wraps these same reads in its engine.begin()
            # block; keep them inside the transaction here too so both
            # backends compute the effective cutoff / lookup snapshot under
            # the same isolation.
            self.conn.execute("BEGIN")

            stamp_attribution = (
                upgrade_attribution
                and bare_index is not None
                and bare_index.complete
                and self._attribution_upgrade_due()
            )
            if stamp_attribution:
                since_day = None
                force_30d = True
            if since_day is None:
                row = self.conn.execute("SELECT MIN(CAST(occurred_at AS DATE)) FROM usage_events").fetchone()
                since_day = row[0] if row and row[0] else datetime.now(UTC).date()

            curated_plugins, flea_entities, flea_plugins = self._curated_flea_lookup()
            do_30d = force_30d or self._last_30d_due()

            # ---- Legacy: usage_tool_daily ----
            # DuckDB 1.5.4: DELETE of this range then bulk INSERT-SELECT of
            # overlapping (day, tool_name, source) keys in the same
            # transaction deterministically hit an internal PRIMARY KEY index
            # assertion ("Failed to append to PRIMARY_usage_tool_daily_*:
            # duplicate key") that aborts the whole process uncatchably —
            # observed in production every ~10-minute tick once ``since_day``'s
            # boundary day held a key that got deleted and reinserted in the
            # same commit. INSERT ... ON CONFLICT DO UPDATE never deletes the
            # row, so it can't hit that path.
            #
            # Stale keys (an event was deleted/corrected so a (day, tool,
            # source) combo no longer has any qualifying events) still need
            # removing to match Postgres semantics — but only keys ABSENT
            # from the freshly computed set, never one that's about to be
            # upserted, so this can never delete-then-reinsert the same key
            # in one transaction (the crash trigger above).
            self.conn.execute(
                """
                DELETE FROM usage_tool_daily
                WHERE day >= ?
                  AND (day, tool_name, source) NOT IN (
                      SELECT CAST(occurred_at AS DATE) AS day, tool_name, source
                      FROM usage_events
                      WHERE CAST(occurred_at AS DATE) >= ?
                        AND tool_name IS NOT NULL
                      GROUP BY day, tool_name, source
                  )
                """,
                [since_day, since_day],
            )
            self.conn.execute(
                """
                INSERT INTO usage_tool_daily
                    (day, tool_name, source, invocations, error_count, distinct_users, distinct_sessions)
                SELECT
                    CAST(occurred_at AS DATE) AS day,
                    tool_name,
                    source,
                    COUNT(*) AS invocations,
                    SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS error_count,
                    COUNT(DISTINCT username) AS distinct_users,
                    COUNT(DISTINCT session_id) AS distinct_sessions
                FROM usage_events
                WHERE CAST(occurred_at AS DATE) >= ?
                  AND tool_name IS NOT NULL
                GROUP BY day, tool_name, source
                ON CONFLICT (day, tool_name, source) DO UPDATE SET
                    invocations = EXCLUDED.invocations,
                    error_count = EXCLUDED.error_count,
                    distinct_users = EXCLUDED.distinct_users,
                    distinct_sessions = EXCLUDED.distinct_sessions
                """,
                [since_day],
            )

            # ---- New: usage_marketplace_item_daily ----
            daily_events = self.conn.execute(
                """
                SELECT
                    CAST(occurred_at AS DATE) AS day,
                    user_id,
                    skill_name,
                    subagent_type,
                    command_name,
                    event_type,
                    COUNT(*) AS invocations,
                    SUM(CASE WHEN is_error THEN 1 ELSE 0 END) AS errors
                FROM usage_events
                WHERE CAST(occurred_at AS DATE) >= ?
                  AND (skill_name IS NOT NULL OR subagent_type IS NOT NULL OR command_name IS NOT NULL)
                GROUP BY 1, user_id, skill_name, subagent_type, command_name, event_type
                """,
                [since_day],
            ).fetchall()
            daily_buckets = _aggregate_events(
                daily_events, curated_plugins, flea_entities, flea_plugins, group_by_day=True, bare_index=bare_index
            )
            # Same DELETE-then-bulk-INSERT-of-overlapping-keys hazard as
            # usage_tool_daily above — see that comment. ON CONFLICT DO
            # UPDATE avoids the delete+reinsert-same-key path entirely. Stale
            # keys (no longer present in daily_buckets — an event was
            # deleted/corrected) are removed via an anti-join against the
            # fresh key set below, never a key about to be upserted, so this
            # can't delete-then-reinsert the same key either.
            if daily_buckets:
                fresh_keys = list(daily_buckets.keys())  # (day, source, type_, parent, name)
                self._delete_stale_by_anti_join(
                    table="usage_marketplace_item_daily",
                    column_defs="day DATE, source VARCHAR, type VARCHAR, parent_plugin VARCHAR, name VARCHAR",
                    key_columns="day, source, type, parent_plugin, name",
                    where_clause="day >= ?",
                    where_params=[since_day],
                    fresh_keys=fresh_keys,
                )
                self.conn.executemany(
                    """
                    INSERT INTO usage_marketplace_item_daily
                        (day, source, type, parent_plugin, name, count, distinct_users, error_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (day, source, type, parent_plugin, name) DO UPDATE SET
                        count = EXCLUDED.count,
                        distinct_users = EXCLUDED.distinct_users,
                        error_count = EXCLUDED.error_count
                    """,
                    [
                        (day, source, type_, parent, name, v["count"], len(v["users"]), v["errors"])
                        for (day, source, type_, parent, name), v in daily_buckets.items()
                    ],
                )
            else:
                self.conn.execute("DELETE FROM usage_marketplace_item_daily WHERE day >= ?", [since_day])

            # ---- usage_marketplace_item_window period_label='last_7d' (full) ----
            cutoff_7d = (datetime.now(UTC) - timedelta(days=7)).date()
            self._rebuild_window("last_7d", cutoff_7d, curated_plugins, flea_entities, flea_plugins, bare_index)

            # ---- usage_marketplace_item_window period_label='last_30d' (hourly) ----
            if do_30d:
                cutoff_30d = (datetime.now(UTC) - timedelta(days=30)).date()
                self._rebuild_window("last_30d", cutoff_30d, curated_plugins, flea_entities, flea_plugins, bare_index)
                self._mark_last_30d_refreshed()

            if stamp_attribution:
                self._mark_attribution_upgraded()

            self.conn.execute("COMMIT")
        except Exception:
            try:
                self.conn.execute("ROLLBACK")
            except Exception:
                pass
            raise


def _top_skill_row(r: Sequence) -> dict:
    attributed = int(r[3] or 0) == 1
    return {
        "skill_name": r[0],
        "invocations": int(r[1]),
        "distinct_users": int(r[2]),
        "source": r[4] if attributed else None,
        "ref_id": (r[5] or None) if attributed else None,
    }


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


def _percentile(values: list[float], p: float) -> float:
    """Pure-Python percentile (linear interpolation)."""
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    idx = p * (n - 1)
    lo, hi = int(idx), min(int(idx) + 1, n - 1)
    frac = idx - lo
    return s[lo] + frac * (s[hi] - s[lo])


# ---------------------------------------------------------------------------
# Query-telemetry table identity (shared by the DuckDB + PG usage repos)
# ---------------------------------------------------------------------------
#
# `app/api/query.py` records the table a query targeted as the FULL path the
# SQL named — `orders`, `analytics.orders`, `bq.finance.ledger`,
# `my-project.analytics.orders`. One physical table therefore has several
# spellings in `audit_log`, and none of them is guaranteed to be its registry
# id. Aggregating on the raw string alone would split a table across rows;
# collapsing every path to its tail segment (the pre-0.77.30 write path) merged
# unrelated same-named tables instead, and mis-reported `registered` in both
# directions.
#
# The identity used for grouping is therefore resolved at read time: a path
# that a registry row owns becomes that row's id (and counts as registered),
# any other path stays exactly as recorded (and counts as unregistered).
# Resolving here rather than at write time also means the mapping applies to
# audit rows already on disk, including bare-name rows written before the
# write path kept full paths.

# Registry key precedence — lower number wins when two rows claim one spelling
# (ids are unique, `name` and `bucket`/`source_table` are not).
_KEY_ID = 0
# bq_fqn and the configured-project path are the SAME strength: the RBAC gate
# resolves a full backtick path via find_by_bq_path(bucket, source_table) and
# never consults bq_fqn, so neither spelling outranks the other — a collision
# between them is broken by registration order, like the gate does.
_KEY_BQ_FQN = 1
_KEY_PROJECT_PATH = 1
_KEY_ALIAS_PATH = 3
_KEY_BUCKET_PATH = 4
_KEY_NAME = 5


def _configured_bq_data_project() -> str | None:
    """The BigQuery data project a full backtick path must name, or None.

    A registry row without ``bq_fqn`` (the legacy shape in `src/db.py`) is
    reachable by full path only as
    ``<configured data project>.<bucket>.<source_table>`` — that is what
    `app/api/query.py`'s backtick pass gates, rejecting any other project
    outright — so the project has to come from config to claim that spelling.
    Returns None on non-BigQuery instances (the accessor yields an
    unconfigured sentinel with an empty project) and on any config-read
    failure: a missing project only costs the extra spelling, and must never
    break the usage dashboard.
    """
    try:
        from connectors.bigquery.access import get_bq_access

        return (get_bq_access().projects.data or "").strip() or None
    except Exception:  # pragma: no cover - config/import edge on non-BQ instances
        return None


def _registry_identity_keys(registry_rows: list, bq_data_project: str | None = None) -> dict[str, str]:
    """Map every SQL spelling of a registered table to its registry id.

    ``registry_rows`` are dicts (or row tuples in ``id, name, source_type,
    bucket, source_table, bq_fqn`` order) ordered oldest-registered-first, so
    that when two rows claim the same spelling the older one wins — the same
    tie-break `TableRegistryRepository.find_by_bq_path` uses for the RBAC gate,
    so the dashboard attributes a shared path to the row the gate charged.

    The spellings, all lowercased:

    * ``id`` — what a bare `FROM <id>` local query records;
    * ``bq_fqn`` — the full `project.dataset.table` backtick path (v51/#343);
    * ``<bq_data_project>.<bucket>.<source_table>`` — the full backtick path of
      a BigQuery row that carries no ``bq_fqn``: the gate resolves such a path
      as `find_by_bq_path(<dataset>, <table>)` against `bucket`/`source_table`
      and rejects any project other than the configured one, so this spelling
      is gated and executable and must not read as unregistered (Devin Review
      on this PR). Claimed only when the caller passes the project;
    * ``<alias>.<bucket>.<source_table>`` — the ATTACH-catalog form users are
      told to write (`bq."dataset"."table"`, `kbc."bucket"."table"`), and the
      form the registry gate accepts for direct BigQuery references;
    * ``<bucket>.<source_table>`` — the same path without the catalog alias;
    * ``name`` — the display name from `agnes catalog`, which is what analysts
      actually type and which may differ from the id (e.g. id
      ``bq.finance.ue`` / name ``ue``).
    """
    project = (bq_data_project or "").strip()
    keys: dict[str, tuple] = {}  # key -> (spelling priority, row order, table id)

    def claim(key: str | None, priority: int, table_id: str, order: int) -> None:
        """Claim ``key`` for ``table_id``: stronger spelling first, then older row.

        Strength first keeps a row's own ``id`` from being shadowed by another
        row's display ``name``. Registration order breaks ties WITHIN a
        strength class, which is what aligns the two full-path spellings with
        the RBAC gate: `find_by_bq_path` resolves such a path to the OLDEST
        registration and never consults ``bq_fqn``, so a newer row's
        ``bq_fqn`` must not outrank an older row's project-path claim and
        credit the dashboard to a row the gate never charged (Devin Review on
        #1122).
        """
        if not key:
            return
        key = key.strip().lower()
        if not key:
            return
        current = keys.get(key)
        if current is None or (priority, order) < (current[0], current[1]):
            keys[key] = (priority, order, table_id)

    for order, raw in enumerate(registry_rows):
        row = (
            raw
            if isinstance(raw, dict)
            else dict(zip(("id", "name", "source_type", "bucket", "source_table", "bq_fqn"), raw))
        )
        table_id = (row.get("id") or "").strip()
        if not table_id:
            continue
        claim(table_id, _KEY_ID, table_id, order)
        claim(row.get("bq_fqn"), _KEY_BQ_FQN, table_id, order)
        bucket = (row.get("bucket") or "").strip()
        source_table = (row.get("source_table") or "").strip()
        if bucket and source_table:
            is_bq = (row.get("source_type") or "") == "bigquery"
            alias = "bq" if is_bq else "kbc"
            # A pre-fix wizard row stores the FULL `<bucket>.<table>` in
            # source_table, so composing it raw yields `in.c-main.in.c-main.orders`
            # and a query naming the REAL path never maps back to this table id —
            # the usage attribution silently drops it. No-op when there is no
            # prefix, so it is safe for BigQuery rows too (Devin Review on #1189).
            from connectors.keboola.storage_api import normalize_source_table

            source_table = normalize_source_table(bucket, source_table)
            if is_bq and project:
                claim(f"{project}.{bucket}.{source_table}", _KEY_PROJECT_PATH, table_id, order)
            claim(f"{alias}.{bucket}.{source_table}", _KEY_ALIAS_PATH, table_id, order)
            claim(f"{bucket}.{source_table}", _KEY_BUCKET_PATH, table_id, order)
        claim(row.get("name"), _KEY_NAME, table_id, order)

    return {key: table_id for key, (_prio, _order, table_id) in keys.items()}


def _resolve_table_identity(recorded: str | None, identity_keys: dict[str, str]) -> tuple:
    """``(display_id, registered)`` for one recorded audit path.

    An unresolved path is NOT reduced to its tail segment: guessing that
    `proj_b.ds2.orders` means the registered `orders` is what produced the
    false `registered=true` this replaces.
    """
    key = (recorded or "").strip().lower()
    resolved = identity_keys.get(key)
    if resolved is not None:
        return resolved, True
    return key, False


def _merge_top_tables(raw_groups: list, identity_keys: dict[str, str], limit: int) -> list[dict]:
    """Fold per-path aggregates onto resolved identities, rank, and cap.

    ``raw_groups`` are ``(recorded_path, queries, failed, scan_bytes, remote,
    local)`` tuples. Ranking is by successful queries (#1121), then attempts,
    then bytes, then id — the last leg only so equal rows order the same way
    on both backends.
    """
    merged: dict[str, dict] = {}
    for path, queries, failed, scan_bytes, remote, local in raw_groups:
        table_id, registered = _resolve_table_identity(path, identity_keys)
        row = merged.setdefault(
            table_id,
            {
                "table_id": table_id,
                "queries": 0,
                "failed": 0,
                "scan_bytes": 0,
                "remote": 0,
                "local": 0,
                "registered": registered,
            },
        )
        row["queries"] += int(queries or 0)
        row["failed"] += int(failed or 0)
        row["scan_bytes"] += int(scan_bytes or 0)
        row["remote"] += int(remote or 0)
        row["local"] += int(local or 0)
    out = sorted(
        merged.values(),
        key=lambda r: (
            -(r["queries"] - r["failed"]),
            -r["queries"],
            -r["scan_bytes"],
            r["table_id"],
        ),
    )
    return out[:limit] if limit and limit > 0 else out


def _merge_frequency(raw_rows: list, identity_keys: dict[str, str]) -> list[dict]:
    """Fold the per-day series onto resolved identities.

    ``raw_rows`` are ``(day, recorded_path, remote, local)`` tuples; days
    arrive newest-first and stay that way.
    """
    merged: dict[tuple, dict] = {}
    order: list = []
    for day, path, remote, local in raw_rows:
        table_id, _registered = _resolve_table_identity(path, identity_keys)
        key = (day, table_id)
        row = merged.get(key)
        if row is None:
            row = {
                "day": day.isoformat() if hasattr(day, "isoformat") else day,
                "table_id": table_id,
                "remote": 0,
                "local": 0,
            }
            merged[key] = row
            order.append(key)
        row["remote"] += int(remote or 0)
        row["local"] += int(local or 0)
    rows = [merged[k] for k in order]
    # Re-sort within a day: merging two paths can change which table leads.
    rows.sort(key=lambda r: r["remote"] + r["local"], reverse=True)
    rows.sort(key=lambda r: r["day"] or "", reverse=True)
    return rows


def _slow_actions_from_raw(raw_rows: list, limit: int) -> list[dict]:
    """Compute p50/p95/p99/max per action from (action, duration_ms) rows."""
    from src.audit_events import OWNER_ONLY_ACTIONS

    action_durations: dict[str, list[float]] = {}
    for action, duration_ms in raw_rows:
        if action not in OWNER_ONLY_ACTIONS:
            action_durations.setdefault(action, []).append(float(duration_ms))
    out = []
    for action, vals in action_durations.items():
        if len(vals) < 5:
            continue
        out.append(
            {
                "action": action,
                "p50": int(_percentile(vals, 0.5)),
                "p95": int(_percentile(vals, 0.95)),
                "p99": int(_percentile(vals, 0.99)),
                "max_ms": int(max(vals)),
                "n": len(vals),
            }
        )
    return sorted(out, key=lambda x: x["p95"], reverse=True)[:limit]
