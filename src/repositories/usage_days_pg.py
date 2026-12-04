from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from typing import cast

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

from src.repositories.usage import (
    _ACTIVITY_BY_DAY,
    _TOKEN_GROUPS,
    _activity_days,
    _session_day_rows,
    _sessions_series,
    _until_end,
)
from src.repositories.usage_pg import _CALLS_SUM, _TURN_KEY, UsagePgRepository

BACKLOG_LIMIT = 5000
APPLY_BATCH = 2000
FAMILIES = ("activity", "sessions", "events")
ADVISORY_LOCK = 0x75646179
FILL_SLICE = 2000
COMPARE_TIMEOUT = "15min"
COMPARE_REPORT_LIMIT = 20

logger = logging.getLogger(__name__)

_MARKERS = {
    "activity": "usage_days_activity",
    "sessions": "usage_days_sessions",
    "events": "usage_days_events",
}
_FILLING = "next:"
_COMPARE = "compare"

_TOKENS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
_COUNTED = (*_TOKENS, *(f"long_prompt_{c}" for c in _TOKENS))
_GROUP_COLUMNS = ("user_id", "session", "day", "model", "basis", "turns", *_COUNTED, "prompts")
_TOKEN_TOTAL = " + ".join(_TOKENS)
_PRICED = "basis IN ('turn', 'session')"

_STORE_ROWS = f"""
    INSERT INTO usage_activity_rows
        (user_id, session, day, model, basis, turns, {", ".join(_COUNTED)}, prompts, started_at, last_instant, in_range)
    SELECT user_id, session, day, model, basis, turns, {", ".join(_COUNTED)}, prompts, started_at, last_instant,
           day BETWEEN CAST((started_at AT TIME ZONE 'UTC') AS DATE)
               AND CAST((last_instant AT TIME ZONE 'UTC') AS DATE)
    FROM (
        SELECT g.user_id, g.session, g.day, COALESCE(g.model, '') AS model, g.basis, SUM(g.turns) AS turns,
               {", ".join(f"COALESCE(SUM(g.{c}), 0) AS {c}" for c in _COUNTED)},
               COALESCE(SUM(g.prompts), 0) AS prompts,
               s.started_at, GREATEST(s.started_at, COALESCE(s.ended_at, s.started_at)) AS last_instant
        FROM ({_TOKEN_GROUPS}) AS g({", ".join(_GROUP_COLUMNS)})
        JOIN usage_session_summary s ON s.session_file = g.session
        GROUP BY g.user_id, g.session, g.day, COALESCE(g.model, ''), g.basis, s.started_at, s.ended_at
    ) x
    RETURNING user_id, day
"""

_ACTIVITY_DAYS_FROM_ROWS = f"""
    INSERT INTO usage_activity_days (user_id, day, model, {", ".join(_COUNTED)}, prompts)
    SELECT user_id, day, model, {", ".join(f"COALESCE(SUM({c}) FILTER (WHERE {_PRICED}), 0)" for c in _COUNTED)},
           COALESCE(SUM(prompts), 0)
    FROM {{source}}
    WHERE in_range
    GROUP BY user_id, day, model
"""
_DAY_SESSIONS_FROM_ROWS = """
    INSERT INTO usage_activity_day_sessions (user_id, day, sessions)
    SELECT user_id, day, COUNT(DISTINCT session)
    FROM {source}
    WHERE in_range AND basis <> 'prompt'
    GROUP BY user_id, day
"""
_TOUCHED = "AND (user_id, day) IN (SELECT u, d FROM unnest(CAST(:users AS text[]), CAST(:days AS date[])) AS t(u, d))"
_TOUCHED_ROWS = (
    "(SELECT r.* FROM unnest(CAST(:users AS text[]), CAST(:days AS date[])) AS t(u, d) "
    "JOIN usage_activity_rows r ON r.user_id = t.u AND r.day = t.d) r"
)

_DAY_RANGE = """
    FROM unnest(CAST(:days AS date[])) AS d(day)
    JOIN {table} src
      ON src.{column} >= CAST(d.day AS timestamp) AT TIME ZONE 'UTC'
     AND src.{column} < CAST(d.day + 1 AS timestamp) AT TIME ZONE 'UTC'
"""
_SUMMARIES_ON_DAYS = f"SELECT d.day, src.* {_DAY_RANGE.format(table='usage_session_summary', column='started_at')}"
_EVENTS_ON_DAYS = f"SELECT d.day, src.* {_DAY_RANGE.format(table='usage_events', column='occurred_at')}"
_SUMMARIES_SINCE = (
    "SELECT CAST((started_at AT TIME ZONE 'UTC') AS DATE) AS day, s.* FROM usage_session_summary s "
    "WHERE started_at >= :since"
)
_EVENTS_SINCE = (
    "SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day, e.* FROM usage_events e WHERE occurred_at >= :since"
)

_SESSION_DAY_COLUMNS = (
    "who, day, user_id, username, active_seconds, wall_seconds, sessions, prompts, skill_invocations, "
    f"{', '.join(_TOKENS)}, calls, tool_errors, last_ended, unattributed_prompts, unattributed_tokens"
)
_SESSION_DAY_SELECT = f"""
    SELECT COALESCE(user_id, username), day, MAX(user_id), MAX(username),
           COALESCE(SUM(active_seconds), 0), COALESCE(SUM(wall_seconds), 0), COUNT(*),
           COALESCE(SUM(user_messages), 0), COALESCE(SUM(skill_invocations), 0),
           {", ".join(f"COALESCE(SUM({c}), 0)" for c in _TOKENS)},
           COALESCE(SUM({_CALLS_SUM}), 0), COALESCE(SUM(tool_errors), 0), MAX(ended_at),
           COALESCE(SUM(user_messages) FILTER (WHERE user_id IS NULL), 0),
           COALESCE(SUM({_TOKEN_TOTAL}) FILTER (WHERE user_id IS NULL), 0)
    FROM ({{source}}) x
    WHERE {UsagePgRepository.REAL_SESSION_PREDICATE}
    GROUP BY COALESCE(user_id, username), day
"""
_EVENT_DAY_SELECT = """
    SELECT day, COALESCE(user_id, username), COUNT(*), SUM(CASE WHEN skill_name IS NOT NULL THEN 1 ELSE 0 END)
    FROM ({source}) x
    GROUP BY day, COALESCE(user_id, username)
"""
_EVENT_SKILL_DAY_SELECT = """
    SELECT day, skill_name, COUNT(*)
    FROM ({source}) x
    WHERE skill_name IS NOT NULL
    GROUP BY day, skill_name
"""

_CHAT_ID = "substring(k FROM '^chat-(.*)[.]jsonl$')"
_SUMMARIES_OF_KEYS = f"""
    SELECT session_file, started_at IS NOT NULL
    FROM usage_session_summary
    WHERE session_file = ANY(CAST(:keys AS text[]))
    UNION
    SELECT session_file, started_at IS NOT NULL
    FROM usage_session_summary
    WHERE session_id = ANY(ARRAY(
              SELECT {_CHAT_ID} FROM unnest(CAST(:keys AS text[])) AS t(k) WHERE k LIKE 'chat-%.jsonl'
          ))
      AND {_TURN_KEY} = ANY(CAST(:keys AS text[]))
"""
_TURN_KEYS_OF = (
    f"SELECT DISTINCT {_TURN_KEY} FROM usage_session_summary WHERE session_file = ANY(CAST(:files AS text[]))"
)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, clock.min, UTC)


def _whole_day(since: datetime) -> date:
    if since.tzinfo is None:
        raise ValueError("a window must start at a timezone-aware UTC midnight")
    moment = since.astimezone(UTC)
    if moment.time() != clock.min:
        raise ValueError(f"a window must start at a UTC midnight, got {since.isoformat()}")
    return moment.date()


def _today() -> date:
    return datetime.now(UTC).date()


def _chat_basename(key: str) -> str | None:
    name = key.rsplit("/", 1)[-1]
    if name != key and name.startswith("chat-") and name.endswith(".jsonl"):
        return name
    return None


class _PinnedEngine:
    def __init__(self, conn: Connection) -> None:
        self._conn = conn

    @contextmanager
    def connect(self) -> Iterator[Connection]:
        yield self._conn

    @contextmanager
    def begin(self) -> Iterator[Connection]:
        yield self._conn


def _pinned(conn: Connection) -> Engine:
    return cast(Engine, _PinnedEngine(conn))


class UsageDaysPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _lock(conn: Connection) -> None:
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(:k)"), {"k": ADVISORY_LOCK})

    @staticmethod
    def _resolve(conn: Connection, keys: Sequence[str]) -> tuple[list[str], list[str]]:
        wanted = {k for k in keys if k}
        wanted |= {b for k in wanted if (b := _chat_basename(k))}
        if not wanted:
            return [], []
        found: dict[str, bool] = {
            r[0]: bool(r[1]) for r in conn.execute(sa.text(_SUMMARIES_OF_KEYS), {"keys": sorted(wanted)})
        }
        turn_keys = {r[0] for r in conn.execute(sa.text(_TURN_KEYS_OF), {"files": sorted(found)}).fetchall()}
        found.update(
            {r[0]: bool(r[1]) for r in conn.execute(sa.text(_SUMMARIES_OF_KEYS), {"keys": sorted(wanted | turn_keys)})}
        )
        files = sorted(found)
        return files, [f for f in files if found[f]]

    @staticmethod
    def _store_rows(conn: Connection, files: Sequence[str]) -> set[tuple]:
        if not files:
            return set()
        ctes, params = UsagePgRepository(_pinned(conn))._active_session_days(
            datetime(1, 1, 1, tzinfo=UTC), session_files=list(files), unbounded=True
        )
        conn.execute(sa.text("SET LOCAL jit = off"))
        return {tuple(r) for r in conn.execute(sa.text(f"WITH {ctes} {_STORE_ROWS}"), params).fetchall()}

    @staticmethod
    def _rebuild_activity_days(conn: Connection, touched: set[tuple]) -> None:
        if not touched:
            return
        pairs = sorted(touched)
        params = {"users": [p[0] for p in pairs], "days": [p[1] for p in pairs]}
        conn.execute(sa.text(f"DELETE FROM usage_activity_days WHERE TRUE {_TOUCHED}"), params)
        conn.execute(sa.text(f"DELETE FROM usage_activity_day_sessions WHERE TRUE {_TOUCHED}"), params)
        conn.execute(sa.text(_ACTIVITY_DAYS_FROM_ROWS.format(source=_TOUCHED_ROWS)), params)
        conn.execute(sa.text(_DAY_SESSIONS_FROM_ROWS.format(source=_TOUCHED_ROWS)), params)

    def _refresh(self, conn: Connection, keys: Sequence[str]) -> int:
        files, started = self._resolve(conn, keys)
        deleted = conn.execute(
            sa.text("DELETE FROM usage_activity_rows WHERE session = ANY(CAST(:s AS text[])) RETURNING user_id, day"),
            {"s": sorted(set(files) | {k for k in keys if k})},
        ).fetchall()
        inserted = self._store_rows(conn, started)
        self._rebuild_activity_days(conn, {tuple(r) for r in deleted} | inserted)
        return len(files)

    def refresh_sessions(self, keys: Sequence[str]) -> int:
        with self._engine.begin() as conn:
            self._lock(conn)
            return self._refresh(conn, list(keys))

    @staticmethod
    def _rebuild_session_days(conn: Connection, days: Sequence[date]) -> int:
        wanted = sorted(set(days))
        if not wanted:
            return 0
        conn.execute(sa.text("DELETE FROM usage_session_days WHERE day = ANY(CAST(:days AS date[]))"), {"days": wanted})
        conn.execute(
            sa.text(
                f"INSERT INTO usage_session_days ({_SESSION_DAY_COLUMNS}) "
                f"{_SESSION_DAY_SELECT.format(source=_SUMMARIES_ON_DAYS)}"
            ),
            {"days": wanted},
        )
        return len(wanted)

    @staticmethod
    def _rebuild_event_days(conn: Connection, days: Sequence[date]) -> int:
        wanted = sorted(set(days))
        if not wanted:
            return 0
        params = {"days": wanted}
        conn.execute(sa.text("DELETE FROM usage_event_days WHERE day = ANY(CAST(:days AS date[]))"), params)
        conn.execute(sa.text("DELETE FROM usage_event_skill_days WHERE day = ANY(CAST(:days AS date[]))"), params)
        conn.execute(
            sa.text(
                "INSERT INTO usage_event_days (day, who, events, skill_events) "
                f"{_EVENT_DAY_SELECT.format(source=_EVENTS_ON_DAYS)}"
            ),
            params,
        )
        conn.execute(
            sa.text(
                "INSERT INTO usage_event_skill_days (day, skill_name, events) "
                f"{_EVENT_SKILL_DAY_SELECT.format(source=_EVENTS_ON_DAYS)}"
            ),
            params,
        )
        return len(wanted)

    def rebuild_session_days(self, days: Sequence[date]) -> int:
        with self._engine.begin() as conn:
            self._lock(conn)
            return self._rebuild_session_days(conn, days)

    def rebuild_event_days(self, days: Sequence[date]) -> int:
        with self._engine.begin() as conn:
            self._lock(conn)
            return self._rebuild_event_days(conn, days)

    @staticmethod
    def _pending(conn: Connection) -> int:
        count = conn.execute(
            sa.text("SELECT count(*) FROM (SELECT 1 FROM usage_days_pending LIMIT :cap) p"),
            {"cap": BACKLOG_LIMIT},
        ).scalar()
        return int(count or 0)

    def apply_pending(self, limit: int = APPLY_BATCH) -> dict[str, int]:
        with self._engine.begin() as conn:
            if not conn.execute(sa.text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": ADVISORY_LOCK}).scalar():
                return {"busy": 1}
            marks = conn.execute(
                sa.text("SELECT id, kind, session_key, day FROM usage_days_pending ORDER BY id LIMIT :n"),
                {"n": limit},
            ).fetchall()
            sessions = sorted({m[2] for m in marks if m[1] == "session" and m[2]})
            summary_days = sorted({m[3] for m in marks if m[1] == "summary_day" and m[3] is not None})
            event_days = sorted({m[3] for m in marks if m[1] == "event_day" and m[3] is not None})
            self._refresh(conn, sessions)
            self._rebuild_session_days(conn, summary_days)
            self._rebuild_event_days(conn, event_days)
            conn.execute(
                sa.text("DELETE FROM usage_days_pending WHERE id = ANY(CAST(:ids AS bigint[]))"),
                {"ids": [m[0] for m in marks]},
            )
            left = self._pending(conn)
        return {
            "sessions": len(sessions),
            "summary_days": len(summary_days),
            "event_days": len(event_days),
            "left": left,
        }

    @staticmethod
    def _state(conn: Connection, family: str) -> tuple[bool, str | None]:
        row = conn.execute(
            sa.text(
                "SELECT items_extracted, file_hash FROM session_processor_state "
                "WHERE processor_name = :p AND session_file = '__rollup__'"
            ),
            {"p": _MARKERS[family]},
        ).fetchone()
        if row is None:
            return False, None
        return bool(row[0]), row[1]

    @staticmethod
    def _set_state(conn: Connection, family: str, complete: bool, cursor: str | None) -> None:
        conn.execute(
            sa.text(
                """
                INSERT INTO session_processor_state
                    (processor_name, session_file, username, processed_at, items_extracted, file_hash)
                VALUES (:p, '__rollup__', 'system', :now, :done, :cursor)
                ON CONFLICT (processor_name, session_file) DO UPDATE SET
                    processed_at = EXCLUDED.processed_at,
                    items_extracted = EXCLUDED.items_extracted,
                    file_hash = EXCLUDED.file_hash
                """
            ),
            {"p": _MARKERS[family], "now": datetime.now(UTC), "done": 1 if complete else 0, "cursor": cursor},
        )

    def ready(self, family: str) -> bool:
        with self._engine.connect() as conn:
            complete, _cursor = self._state(conn, family)
            return complete and self._pending(conn) < BACKLOG_LIMIT

    def mark_incomplete(self, family: str) -> None:
        if family not in FAMILIES:
            raise ValueError(f"unknown family {family!r}")
        with self._engine.begin() as conn:
            self._set_state(conn, family, False, None)

    def _fill_activity(self, conn: Connection, cursor: str | None) -> str:
        if cursor is None:
            conn.execute(sa.text("TRUNCATE usage_activity_rows, usage_activity_days, usage_activity_day_sessions"))
            return _FILLING
        after = cursor[len(_FILLING) :]
        slice_ = conn.execute(
            sa.text(
                "SELECT session_file, started_at IS NOT NULL FROM usage_session_summary "
                "WHERE session_file > :after ORDER BY session_file LIMIT :n"
            ),
            {"after": after, "n": FILL_SLICE},
        ).fetchall()
        if not slice_:
            conn.execute(sa.text("DELETE FROM usage_activity_rows WHERE session > :after"), {"after": after})
            conn.execute(sa.text("TRUNCATE usage_activity_days, usage_activity_day_sessions"))
            conn.execute(sa.text(_ACTIVITY_DAYS_FROM_ROWS.format(source="usage_activity_rows")))
            conn.execute(sa.text(_DAY_SESSIONS_FROM_ROWS.format(source="usage_activity_rows")))
            return _COMPARE
        last = slice_[-1][0]
        conn.execute(
            sa.text("DELETE FROM usage_activity_rows WHERE session > :after AND session <= :last"),
            {"after": after, "last": last},
        )
        self._store_rows(conn, [r[0] for r in slice_ if r[1]])
        return _FILLING + last

    def _fill_days(self, conn: Connection, family: str, cursor: str | None) -> str:
        if family == "sessions":
            tables: tuple[str, ...] = ("usage_session_days",)
            source, column, rebuild = "usage_session_summary", "started_at", self._rebuild_session_days
        else:
            tables = ("usage_event_days", "usage_event_skill_days")
            source, column, rebuild = "usage_events", "occurred_at", self._rebuild_event_days
        if cursor is None:
            conn.execute(sa.text(f"TRUNCATE {', '.join(tables)}"))
            return _FILLING
        done = cursor[len(_FILLING) :]
        if done:
            newest = conn.execute(
                sa.text(f"SELECT max({column}) FROM {source} WHERE {column} < :before"),
                {"before": _midnight(date.fromisoformat(done))},
            ).scalar()
        else:
            newest = conn.execute(sa.text(f"SELECT max({column}) FROM {source}")).scalar()
        if newest is None:
            return _COMPARE
        day = newest.astimezone(UTC).date()
        rebuild(conn, [day])
        return _FILLING + day.isoformat()

    def _fill(self, family: str, deadline: float) -> dict:
        steps = 0
        while True:
            with self._engine.begin() as conn:
                self._lock(conn)
                complete, cursor = self._state(conn, family)
                if complete or cursor == _COMPARE:
                    return {"done": True, "steps": steps}
                if family == "activity":
                    cursor = self._fill_activity(conn, cursor)
                else:
                    cursor = self._fill_days(conn, family, cursor)
                self._set_state(conn, family, False, cursor)
            steps += 1
            if cursor == _COMPARE:
                return {"done": True, "steps": steps}
            if time.monotonic() >= deadline:
                return {"done": False, "steps": steps}

    def backfill_step(self, budget_seconds: float = 20.0) -> dict:
        with self._engine.connect() as conn:
            states = {family: self._state(conn, family) for family in FAMILIES}
        waiting = [f for f in FAMILIES if not states[f][0] and states[f][1] == _COMPARE]
        if waiting:
            compared: dict = {}
            for family in waiting:
                differences = self.compare(family)
                with self._engine.begin() as conn:
                    self._lock(conn)
                    if self._state(conn, family) != (False, _COMPARE):
                        compared[family] = "moved"
                        continue
                    if differences:
                        logger.warning("usage_days: the %s fill differs from today's reads: %s", family, differences)
                    self._set_state(conn, family, not differences, None)
                compared[family] = differences or "complete"
            return {"compared": compared}
        filling = [f for f in FAMILIES if not states[f][0]]
        if not filling:
            return {"complete": True}
        deadline = time.monotonic() + budget_seconds
        filled: dict = {}
        for family in filling:
            filled[family] = self._fill(family, deadline)
            if not filled[family]["done"]:
                break
        return {"filled": filled}

    @staticmethod
    def _window(since: datetime, until: date | None) -> dict:
        since_day = _whole_day(since)
        today = _today()
        params: dict = {
            "since": _midnight(since_day),
            "since_day": since_day,
            "upper": today if until is None else min(until, today),
        }
        if until is not None:
            params["until_end"] = _until_end(until)
        return params

    @staticmethod
    def _stray(params: dict) -> str:
        where = "NOT in_range AND day >= :since_day AND day <= :upper AND last_instant >= :since"
        return where + (" AND started_at < :until_end" if "until_end" in params else "")

    def _token_sums(
        self, conn: Connection, since: datetime, until: date | None, user_ids: Sequence[str] | None, by_day: bool
    ) -> list[tuple]:
        params = self._window(since, until)
        people = ""
        if user_ids is not None:
            params["user_ids"] = list(user_ids)
            people = " AND user_id = ANY(CAST(:user_ids AS text[]))"
        key = "user_id, day" if by_day else "user_id"
        stray = ", ".join(f"CASE WHEN {_PRICED} THEN {c} ELSE 0 END" for c in _COUNTED)
        sums = ", ".join(f"CAST(SUM({c}) AS bigint)" for c in (*_COUNTED, "prompts"))
        sql = f"""
            SELECT {key}, model, {sums}
            FROM (
                SELECT user_id, day, model, {", ".join(_COUNTED)}, prompts
                FROM usage_activity_days
                WHERE day >= :since_day AND day <= :upper{people}
                UNION ALL
                SELECT user_id, day, model, {stray}, prompts
                FROM usage_activity_rows
                WHERE {self._stray(params)}{people}
            ) x
            GROUP BY {key}, model
            ORDER BY {key}, model
        """
        width = 2 if by_day else 1
        return [
            (*row[:width], row[width] or None, *(int(v or 0) for v in row[width + 1 :]))
            for row in conn.execute(sa.text(sql), params).fetchall()
        ]

    def token_sums(
        self, since: datetime, until: date | None, user_ids: Sequence[str] | None, by_day: bool
    ) -> list[tuple]:
        if user_ids is not None and not user_ids:
            return []
        with self._engine.connect() as conn:
            return self._token_sums(conn, since, until, user_ids, by_day)

    def _activity_per(self, conn: Connection, since: datetime, key: str) -> Sequence:
        params = self._window(since, None)
        return conn.execute(
            sa.text(
                f"""
                SELECT {key}, SUM(sessions), SUM(prompts), SUM(tokens)
                FROM (
                    SELECT user_id, day, 0 AS sessions, prompts, {_TOKEN_TOTAL} AS tokens
                    FROM usage_activity_days WHERE day >= :since_day AND day <= :upper
                    UNION ALL
                    SELECT user_id, day, sessions, 0, 0
                    FROM usage_activity_day_sessions WHERE day >= :since_day AND day <= :upper
                    UNION ALL
                    SELECT user_id, day, COUNT(DISTINCT session) FILTER (WHERE basis <> 'prompt'), SUM(prompts),
                           SUM({_TOKEN_TOTAL})
                    FROM usage_activity_rows WHERE {self._stray(params)}
                    GROUP BY user_id, day
                ) x
                GROUP BY {key}
                ORDER BY {key}
                """
            ),
            params,
        ).fetchall()

    def activity_by_day(self, since: datetime) -> list[dict]:
        with self._engine.connect() as conn:
            return _activity_days(self._activity_per(conn, since, "day"))

    @staticmethod
    def _adoption_kpis(conn: Connection, since: datetime) -> dict:
        since_day = _whole_day(since)
        s = conn.execute(
            sa.text(
                f"""SELECT COALESCE(SUM(active_seconds), 0), COALESCE(SUM(wall_seconds), 0),
                           COALESCE(SUM(sessions), 0), COALESCE(SUM(prompts), 0),
                           COALESCE(SUM(skill_invocations), 0), COALESCE(SUM({_TOKEN_TOTAL}), 0),
                           COALESCE(SUM(calls), 0), COALESCE(SUM(tool_errors), 0), COUNT(DISTINCT who)
                    FROM usage_session_days WHERE day >= :d"""
            ),
            {"d": since_day},
        ).one()
        skills = conn.execute(
            sa.text("SELECT COUNT(DISTINCT skill_name) FROM usage_event_skill_days WHERE day >= :d"),
            {"d": since_day},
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
            "distinct_skills": int(skills or 0),
        }

    def adoption_kpis(self, since: datetime) -> dict:
        with self._engine.connect() as conn:
            return self._adoption_kpis(conn, since)

    def adoption_top_users(self, since: datetime, limit: int = 10) -> list[dict]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"""SELECT MAX(user_id), MAX(username), COALESCE(SUM(active_seconds), 0) AS total_active,
                               SUM(sessions), COALESCE(SUM(prompts), 0), COALESCE(SUM({_TOKEN_TOTAL}), 0),
                               MAX(last_ended)
                        FROM usage_session_days WHERE day >= :d
                        GROUP BY who ORDER BY total_active DESC LIMIT :lim"""
                ),
                {"d": _whole_day(since), "lim": limit},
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

    @staticmethod
    def _adoption_sessions_series(conn: Connection, start_date: date) -> dict[date, dict]:
        rows = conn.execute(
            sa.text(
                f"""SELECT day, COALESCE(SUM(active_seconds), 0), COALESCE(SUM(wall_seconds), 0),
                           COALESCE(SUM(sessions), 0), COALESCE(SUM(prompts), 0),
                           COALESCE(SUM({_TOKEN_TOTAL}), 0), COALESCE(SUM(calls), 0),
                           COALESCE(SUM(unattributed_prompts), 0), COALESCE(SUM(unattributed_tokens), 0)
                    FROM usage_session_days WHERE day >= :sd
                    GROUP BY day ORDER BY day"""
            ),
            {"sd": start_date},
        ).fetchall()
        return _sessions_series(rows)

    def adoption_sessions_series(self, start_date: date) -> dict[date, dict]:
        with self._engine.connect() as conn:
            return self._adoption_sessions_series(conn, start_date)

    @staticmethod
    def _adoption_events_series(conn: Connection, start_date: date) -> dict[date, dict]:
        rows = conn.execute(
            sa.text(
                "SELECT day, COUNT(*), SUM(skill_events) FROM usage_event_days WHERE day >= :sd "
                "GROUP BY day ORDER BY day"
            ),
            {"sd": start_date},
        ).fetchall()
        return {r[0]: {"active_users": int(r[1] or 0), "skill_events": int(r[2] or 0)} for r in rows}

    def adoption_events_series(self, start_date: date) -> dict[date, dict]:
        with self._engine.connect() as conn:
            return self._adoption_events_series(conn, start_date)

    @staticmethod
    def _adoption_session_days(conn: Connection, since: datetime, until: date) -> list[dict]:
        rows = conn.execute(
            sa.text(
                f"SELECT user_id, username, day, sessions, prompts, {', '.join(_TOKENS)} "
                "FROM usage_session_days WHERE day >= :d AND day <= :u ORDER BY day, who"
            ),
            {"d": _whole_day(since), "u": until},
        ).fetchall()
        return _session_day_rows(rows)

    def adoption_session_days(self, since: datetime, until: date) -> list[dict]:
        with self._engine.connect() as conn:
            return self._adoption_session_days(conn, since, until)

    def compare(self, family: str, days: Sequence[int] = (7, 30, 90)) -> list[str]:
        if family not in FAMILIES:
            raise ValueError(f"unknown family {family!r}")
        today = _today()
        differences: list[str] = []
        with self._engine.connect() as conn:
            conn.execute(sa.text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            conn.execute(sa.text(f"SET LOCAL statement_timeout = '{COMPARE_TIMEOUT}'"))
            conn.execute(sa.text("SET LOCAL jit = off"))
            marks = conn.execute(sa.text("SELECT kind, session_key, day FROM usage_days_pending")).fetchall()
            today_path = UsagePgRepository(_pinned(conn))
            check = {
                "activity": self._compare_activity,
                "sessions": self._compare_sessions,
                "events": self._compare_events,
            }[family]
            for period in days:
                since = _midnight(today - timedelta(days=period - 1))
                differences += check(conn, today_path, since, f"{family} {period}d", marks)
            conn.rollback()
        return differences[:COMPARE_REPORT_LIMIT]

    def _compare_activity(
        self, conn: Connection, today_path: UsagePgRepository, since: datetime, label: str, marks: Sequence
    ) -> list[str]:
        keys = sorted({m[1] for m in marks if m[0] == "session" and m[1]})
        files, _started = self._resolve(conn, keys)
        touched = {
            r[0]
            for r in conn.execute(
                sa.text(
                    "SELECT user_id FROM usage_activity_rows WHERE session = ANY(CAST(:s AS text[])) "
                    "UNION SELECT user_id FROM usage_session_summary "
                    "WHERE session_file = ANY(CAST(:s AS text[])) AND user_id IS NOT NULL"
                ),
                {"s": sorted(set(files) | set(keys))},
            ).fetchall()
        }
        ctes, params = today_path._active_session_days(since)
        sums = ", ".join(f"COALESCE(SUM({c}) FILTER (WHERE {_PRICED}), 0)" for c in _COUNTED)
        tokens_today = conn.execute(
            sa.text(
                f"WITH {ctes} SELECT user_id, NULLIF(COALESCE(model, ''), ''), {sums}, COALESCE(SUM(prompts), 0) "
                "FROM token_groups GROUP BY user_id, COALESCE(model, '')"
            ),
            params,
        ).fetchall()
        days_today = conn.execute(
            sa.text(
                f"WITH {ctes} SELECT user_id, day, COUNT(DISTINCT CASE WHEN counted THEN session END), "
                "COALESCE(SUM(prompts), 0), COALESCE(SUM(tokens), 0) FROM active GROUP BY user_id, day"
            ),
            params,
        ).fetchall()
        out = _differ(
            f"{label} tokens",
            {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in tokens_today if r[0] not in touched},
            {
                (r[0], r[1]): tuple(r[2:])
                for r in self._token_sums(conn, since, None, None, False)
                if r[0] not in touched
            },
        )
        out += _differ(
            f"{label} person days",
            {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in days_today if r[0] not in touched},
            {
                (r[0], r[1]): tuple(int(v or 0) for v in r[2:])
                for r in self._activity_per(conn, since, "user_id, day")
                if r[0] not in touched
            },
        )
        if not touched:
            want = conn.execute(sa.text(f"WITH {ctes} {_ACTIVITY_BY_DAY}"), params).fetchall()
            out += _differ(
                f"{label} by day",
                {d["day"]: d for d in _activity_days(want)},
                {d["day"]: d for d in _activity_days(self._activity_per(conn, since, "day"))},
            )
        return out

    def _compare_sessions(
        self, conn: Connection, today_path: UsagePgRepository, since: datetime, label: str, marks: Sequence
    ) -> list[str]:
        pending = {m[2] for m in marks if m[0] == "summary_day"}
        since_day = since.date()
        source = conn.execute(sa.text(_SESSION_DAY_SELECT.format(source=_SUMMARIES_SINCE)), {"since": since}).fetchall()
        stored = conn.execute(
            sa.text(f"SELECT {_SESSION_DAY_COLUMNS} FROM usage_session_days WHERE day >= :d"), {"d": since_day}
        ).fetchall()
        out = _differ(
            f"{label} rows",
            {(r[0], r[1]): tuple(r[2:]) for r in source if r[1] not in pending},
            {(r[0], r[1]): tuple(r[2:]) for r in stored if r[1] not in pending},
        )
        out += _differ(
            f"{label} series",
            {d: v for d, v in today_path.adoption_sessions_series(since_day).items() if d not in pending},
            {d: v for d, v in self._adoption_sessions_series(conn, since_day).items() if d not in pending},
        )
        far = _today() + timedelta(days=36500)
        out += _differ(
            f"{label} person days",
            _keyed(today_path.adoption_session_days(since, far), pending),
            _keyed(self._adoption_session_days(conn, since, far), pending),
        )
        if not {d for d in pending if d >= since_day}:
            out += _differ(
                f"{label} kpis",
                _without(today_path.adoption_kpis(since), "distinct_skills"),
                _without(self._adoption_kpis(conn, since), "distinct_skills"),
            )
        return out

    def _compare_events(
        self, conn: Connection, today_path: UsagePgRepository, since: datetime, label: str, marks: Sequence
    ) -> list[str]:
        pending = {m[2] for m in marks if m[0] == "event_day"}
        since_day = since.date()
        out = _differ(
            f"{label} series",
            {d: v for d, v in today_path.adoption_events_series(since_day).items() if d not in pending},
            {d: v for d, v in self._adoption_events_series(conn, since_day).items() if d not in pending},
        )
        for name, select, table, columns in (
            ("people", _EVENT_DAY_SELECT, "usage_event_days", "day, who, events, skill_events"),
            ("skills", _EVENT_SKILL_DAY_SELECT, "usage_event_skill_days", "day, skill_name, events"),
        ):
            source = conn.execute(sa.text(select.format(source=_EVENTS_SINCE)), {"since": since}).fetchall()
            stored = conn.execute(
                sa.text(f"SELECT {columns} FROM {table} WHERE day >= :d"), {"d": since_day}
            ).fetchall()
            out += _differ(
                f"{label} {name}",
                {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in source if r[0] not in pending},
                {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in stored if r[0] not in pending},
            )
        if not {d for d in pending if d >= since_day}:
            out += _differ(
                f"{label} distinct skills",
                {"distinct_skills": today_path.adoption_kpis(since)["distinct_skills"]},
                {"distinct_skills": self._adoption_kpis(conn, since)["distinct_skills"]},
            )
        return out


def _keyed(rows: list[dict], pending: set) -> dict:
    return {(r["user_id"], r["username"], r["day"]): r for r in rows if date.fromisoformat(r["day"]) not in pending}


def _without(values: dict, key: str) -> dict:
    return {k: v for k, v in values.items() if k != key}


def _differ(label: str, want: dict, got: dict) -> list[str]:
    return [
        f"{label} {key!r}: today {want.get(key)!r}, tables {got.get(key)!r}"
        for key in sorted(set(want) | set(got), key=repr)
        if want.get(key) != got.get(key)
    ]
