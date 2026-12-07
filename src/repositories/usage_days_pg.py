from __future__ import annotations

import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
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
DELTA_BATCH = 20000
DRAIN_SECONDS = 30.0
FAMILIES = ("activity", "sessions", "events")
ADVISORY_LOCK = 0x75646179
FILL_SLICE = 2000
COMPARE_TIMEOUT = "15min"
COMPARE_REPORT_LIMIT = 20
COMPARE_PENDING_SHARE = 0.02
APPLY_LOCK_TIMEOUT = "30s"
TOO_MUCH_PENDING = "too much pending to compare"

logger = logging.getLogger(__name__)

_MARKERS = {
    "activity": "usage_days_activity",
    "sessions": "usage_days_sessions",
    "events": "usage_days_event_counts",
}
_MARK_KINDS = {"activity": "session", "sessions": "summary_day"}
_FILLING = "next:"
_COMPARE = "compare"
_FAILED = "failed:"
_LOCK_NOT_AVAILABLE = "55P03"
_MARK_IDS = """
    SELECT id FROM usage_days_pending
    WHERE kind = 'session' AND session_key = ANY(CAST(:sessions AS text[]))
    UNION ALL
    SELECT id FROM usage_days_pending
    WHERE kind = 'summary_day' AND session_key IS NULL AND day = ANY(CAST(:summary_days AS date[]))
"""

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
_SUMMARIES_SINCE = (
    "SELECT CAST((started_at AT TIME ZONE 'UTC') AS DATE) AS day, s.* FROM usage_session_summary s "
    "WHERE started_at >= :since"
)
_EVENTS_ALL = "SELECT CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day, e.* FROM usage_events e"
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
_EVENT_DAYS_NOW = """
    SELECT day, who, SUM(events) AS events, SUM(skill_events) AS skill_events
    FROM (
        SELECT day, who, events, skill_events FROM usage_event_counts WHERE {where}
        UNION ALL
        SELECT day, who, events, skill_events FROM usage_event_day_deltas WHERE who IS NOT NULL AND {where}
    ) e
    GROUP BY day, who
    HAVING SUM(events) <> 0
"""
_EVENT_SKILL_DAYS_NOW = """
    SELECT day, skill_name, SUM(events) AS events
    FROM (
        SELECT day, skill_name, events FROM usage_skill_event_counts WHERE {where}
        UNION ALL
        SELECT day, skill_name, events FROM usage_event_day_deltas WHERE skill_name IS NOT NULL AND {where}
    ) e
    GROUP BY day, skill_name
    HAVING SUM(events) <> 0
"""
_FILL_EVENTS = f"""
    WITH gone AS (DELETE FROM usage_event_day_deltas),
    people AS (
        INSERT INTO usage_event_counts (day, who, events, skill_events)
        {_EVENT_DAY_SELECT.format(source=_EVENTS_ALL)}
    )
    INSERT INTO usage_skill_event_counts (day, skill_name, events)
    {_EVENT_SKILL_DAY_SELECT.format(source=_EVENTS_ALL)}
"""
_FOLD_DELTAS = """
    WITH taken AS (
        DELETE FROM usage_event_day_deltas
        WHERE id IN (SELECT id FROM usage_event_day_deltas ORDER BY id LIMIT :n)
        RETURNING day, who, skill_name, events, skill_events
    ),
    people AS (
        INSERT INTO usage_event_counts (day, who, events, skill_events)
        SELECT day, who, SUM(events), SUM(skill_events) FROM taken WHERE who IS NOT NULL GROUP BY day, who
        ON CONFLICT (day, who) DO UPDATE SET
            events = usage_event_counts.events + EXCLUDED.events,
            skill_events = usage_event_counts.skill_events + EXCLUDED.skill_events
        RETURNING day, who, events
    ),
    skills AS (
        INSERT INTO usage_skill_event_counts (day, skill_name, events)
        SELECT day, skill_name, SUM(events) FROM taken WHERE skill_name IS NOT NULL GROUP BY day, skill_name
        ON CONFLICT (day, skill_name) DO UPDATE SET events = usage_skill_event_counts.events + EXCLUDED.events
        RETURNING day, skill_name, events
    )
    SELECT (SELECT count(*) FROM taken),
           ARRAY(SELECT day FROM people WHERE events = 0), ARRAY(SELECT who FROM people WHERE events = 0),
           ARRAY(SELECT day FROM skills WHERE events = 0), ARRAY(SELECT skill_name FROM skills WHERE events = 0)
"""


def _events_now(where: str) -> str:
    return _EVENT_DAYS_NOW.format(where=where)


def _skills_now(where: str) -> str:
    return _EVENT_SKILL_DAYS_NOW.format(where=where)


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


@dataclass
class _Window:
    since: datetime
    until: date | None
    label: str
    marks: Sequence
    seen: set
    skipped: set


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

    def rebuild_session_days(self, days: Sequence[date]) -> int:
        with self._engine.begin() as conn:
            self._lock(conn)
            return self._rebuild_session_days(conn, days)

    @staticmethod
    def _pending(conn: Connection, kind: str | None = None) -> int:
        where = "" if kind is None else "WHERE kind = :kind"
        count = conn.execute(
            sa.text(f"SELECT count(*) FROM (SELECT 1 FROM usage_days_pending {where} LIMIT :cap) p"),
            {"cap": BACKLOG_LIMIT, "kind": kind},
        ).scalar()
        return int(count or 0)

    @staticmethod
    def _deltas(conn: Connection) -> int:
        count = conn.execute(
            sa.text("SELECT count(*) FROM (SELECT 1 FROM usage_event_day_deltas LIMIT :cap) d"),
            {"cap": BACKLOG_LIMIT},
        ).scalar()
        return int(count or 0)

    def _backlog(self, conn: Connection, family: str) -> int:
        if family == "events":
            return self._deltas(conn)
        return self._pending(conn, _MARK_KINDS[family])

    @staticmethod
    def _fold_deltas(conn: Connection, limit: int) -> int:
        row = conn.execute(sa.text(_FOLD_DELTAS), {"n": limit}).one()
        conn.execute(
            sa.text(
                "DELETE FROM usage_event_counts WHERE events = 0 AND (day, who) IN "
                "(SELECT d, w FROM unnest(CAST(:days AS date[]), CAST(:whos AS text[])) AS t(d, w))"
            ),
            {"days": list(row[1]), "whos": list(row[2])},
        )
        conn.execute(
            sa.text(
                "DELETE FROM usage_skill_event_counts WHERE events = 0 AND (day, skill_name) IN "
                "(SELECT d, s FROM unnest(CAST(:days AS date[]), CAST(:skills AS text[])) AS t(d, s))"
            ),
            {"days": list(row[3]), "skills": list(row[4])},
        )
        return int(row[0] or 0)

    def _apply(self, conn: Connection, limit: int) -> dict[str, int]:
        marks = conn.execute(
            sa.text("SELECT id, kind, session_key, day FROM usage_days_pending ORDER BY id LIMIT :n"),
            {"n": limit},
        ).fetchall()
        keys = {
            "sessions": sorted({m[2] for m in marks if m[1] == "session" and m[2]}),
            "summary_days": sorted({m[3] for m in marks if m[1] == "summary_day" and m[3] is not None}),
        }
        ids = {m[0] for m in marks} | {r[0] for r in conn.execute(sa.text(_MARK_IDS), keys).fetchall()}
        self._refresh(conn, keys["sessions"])
        self._rebuild_session_days(conn, keys["summary_days"])
        conn.execute(
            sa.text("DELETE FROM usage_days_pending WHERE id = ANY(CAST(:ids AS bigint[]))"), {"ids": sorted(ids)}
        )
        folded = self._fold_deltas(conn, DELTA_BATCH)
        return {
            **{name: len(values) for name, values in keys.items()},
            "event_deltas": folded,
            "marks": len(ids),
            "left": self._pending(conn) + self._deltas(conn),
        }

    def apply_pending(self, limit: int = APPLY_BATCH) -> dict[str, int]:
        with self._engine.connect() as conn:
            try:
                with conn.begin():
                    conn.execute(sa.text(f"SET LOCAL lock_timeout = '{APPLY_LOCK_TIMEOUT}'"))
                    self._lock(conn)
                    conn.execute(sa.text("SET LOCAL lock_timeout = DEFAULT"))
                    return self._apply(conn, limit)
            except sa.exc.OperationalError as exc:
                if getattr(exc.orig, "sqlstate", None) != _LOCK_NOT_AVAILABLE:
                    raise
                return {"busy": 1}

    def drain_pending(self, seconds: float = DRAIN_SECONDS) -> dict[str, int]:
        deadline = time.monotonic() + seconds
        while True:
            result = self.apply_pending()
            if result.get("busy") or result["left"] == 0 or time.monotonic() >= deadline:
                return result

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
            return complete and self._backlog(conn, family) < BACKLOG_LIMIT

    def mark_incomplete(self, family: str) -> None:
        if family not in FAMILIES:
            raise ValueError(f"unknown family {family!r}")
        with self._engine.begin() as conn:
            self._set_state(conn, family, False, _FAILED + _today().isoformat())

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

    def _fill_days(self, conn: Connection, cursor: str | None) -> str:
        source, column = "usage_session_summary", "started_at"
        if cursor is None:
            conn.execute(sa.text("TRUNCATE usage_session_days"))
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
        self._rebuild_session_days(conn, [day])
        return _FILLING + day.isoformat()

    def _fill_events(self) -> dict:
        with self._engine.begin() as conn:
            self._lock(conn)
            complete, cursor = self._state(conn, "events")
            if complete or cursor == _COMPARE:
                return {"done": True, "steps": 0}
            conn.execute(sa.text(f"SET LOCAL statement_timeout = '{COMPARE_TIMEOUT}'"))
            conn.execute(sa.text("SET LOCAL jit = off"))
            conn.execute(sa.text("DELETE FROM usage_event_counts"))
            conn.execute(sa.text("DELETE FROM usage_skill_event_counts"))
            conn.execute(sa.text(_FILL_EVENTS))
            self._set_state(conn, "events", False, _COMPARE)
        return {"done": True, "steps": 1}

    def _fill(self, family: str, deadline: float) -> dict:
        if family == "events":
            return self._fill_events()
        steps = 0
        while True:
            with self._engine.begin() as conn:
                self._lock(conn)
                complete, cursor = self._state(conn, family)
                if complete or cursor == _COMPARE:
                    return {"done": True, "steps": steps}
                if cursor is not None and cursor.startswith(_FAILED):
                    cursor = None
                if family == "activity":
                    cursor = self._fill_activity(conn, cursor)
                else:
                    cursor = self._fill_days(conn, cursor)
                self._set_state(conn, family, False, cursor)
            steps += 1
            if cursor == _COMPARE:
                return {"done": True, "steps": steps}
            if time.monotonic() >= deadline:
                return {"done": False, "steps": steps}

    def backfill_step(self, budget_seconds: float = 20.0) -> dict:
        with self._engine.connect() as conn:
            states = {family: self._state(conn, family) for family in FAMILIES}
            backlog = {family: self._backlog(conn, family) for family in FAMILIES}
        today = _today()
        failed_today = _FAILED + today.isoformat()
        waiting = [f for f in FAMILIES if not states[f][0] and states[f][1] == _COMPARE]
        compared: dict = {}
        for family in waiting:
            if backlog[family] >= BACKLOG_LIMIT:
                compared[family] = "backlog"
                continue
            self.drain_pending()
            differences = self.compare(family, until=today - timedelta(days=1))
            with self._engine.begin() as conn:
                self._lock(conn)
                if self._state(conn, family) != (False, _COMPARE):
                    compared[family] = "moved"
                    continue
                real, coverage = split_coverage(differences)
                if real:
                    logger.warning("usage_days: the %s fill differs from today's reads: %s", family, differences)
                    self._set_state(conn, family, False, failed_today)
                elif coverage:
                    logger.info("usage_days: %s not compared yet, %s", family, coverage)
                    compared[family] = "pending"
                    continue
                else:
                    self._set_state(conn, family, True, None)
            compared[family] = differences or "complete"
        if any(result != "backlog" for result in compared.values()):
            return {"compared": compared}
        filling = [
            f for f in FAMILIES if not states[f][0] and states[f][1] != _COMPARE and states[f][1] != failed_today
        ]
        if not filling:
            if all(states[f][0] for f in FAMILIES):
                return {"complete": True}
            return {"waiting": {f: states[f][1] for f in FAMILIES if not states[f][0]}}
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
        upper = today if until is None else min(until, today)
        params: dict = {
            "since": _midnight(since_day),
            "since_day": since_day,
            "upper": upper,
            "after_upper": _midnight(upper + timedelta(days=1)),
        }
        if until is not None:
            params["until_end"] = _until_end(until)
        return params

    @staticmethod
    def _stray(params: dict) -> str:
        where = "NOT in_range AND day >= :since_day AND day <= :upper AND last_instant >= :since"
        return where + (" AND started_at < :until_end" if "until_end" in params else "")

    @staticmethod
    def _beyond(params: dict) -> str:
        where = (
            "session IN (SELECT session_file FROM usage_session_summary WHERE started_at >= :after_upper) "
            "AND basis IN ('session', 'prompt') AND day > :upper AND day >= :since_day "
            "AND day = CAST((started_at AT TIME ZONE 'UTC') AS DATE) AND last_instant >= :since"
        )
        if "until_end" in params:
            where += " AND started_at < :until_end"
        return f"(SELECT * FROM usage_activity_rows WHERE {where}) b"

    def _token_sums(
        self, conn: Connection, since: datetime, until: date | None, user_ids: Sequence[str] | None, by_day: bool
    ) -> list[tuple]:
        params = self._window(since, until)
        people = ""
        if user_ids is not None:
            params["user_ids"] = list(user_ids)
            people = " AND user_id = ANY(CAST(:user_ids AS text[]))"
        key = "user_id, day" if by_day else "user_id"
        priced = ", ".join(f"CASE WHEN {_PRICED} THEN {c} ELSE 0 END" for c in _COUNTED)
        sums = ", ".join(f"CAST(SUM({c}) AS bigint)" for c in (*_COUNTED, "prompts"))
        sql = f"""
            SELECT {key}, model, {sums}
            FROM (
                SELECT user_id, day, model, {", ".join(_COUNTED)}, prompts
                FROM usage_activity_days
                WHERE day >= :since_day AND day <= :upper{people}
                UNION ALL
                SELECT user_id, day, model, {priced}, prompts
                FROM usage_activity_rows
                WHERE {self._stray(params)}{people}
                UNION ALL
                SELECT user_id, day, model, {priced}, prompts
                FROM {self._beyond(params)}
                WHERE TRUE{people}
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

    def _activity_per(self, conn: Connection, since: datetime, until: date | None, key: str) -> Sequence:
        params = self._window(since, until)
        counted = f"COUNT(DISTINCT session) FILTER (WHERE basis <> 'prompt'), SUM(prompts), SUM({_TOKEN_TOTAL})"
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
                    SELECT user_id, day, {counted}
                    FROM usage_activity_rows WHERE {self._stray(params)}
                    GROUP BY user_id, day
                    UNION ALL
                    SELECT user_id, day, {counted}
                    FROM {self._beyond(params)}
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
            return _activity_days(self._activity_per(conn, since, None, "day"))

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
            sa.text(f"SELECT COUNT(DISTINCT skill_name) FROM ({_skills_now('day >= :d')}) s"),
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
                f"SELECT day, COUNT(*), SUM(skill_events) FROM ({_events_now('day >= :sd')}) e GROUP BY day ORDER BY day"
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

    def compare(self, family: str, days: Sequence[int] = (7, 30, 90), until: date | None = None) -> list[str]:
        if family not in FAMILIES:
            raise ValueError(f"unknown family {family!r}")
        end = _today() if until is None else until
        differences: list[str] = []
        seen: set = set()
        skipped: set = set()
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
                since = _midnight(end - timedelta(days=period - 1))
                window = _Window(since, until, f"{family} {period}d", marks, seen, skipped)
                differences += check(conn, today_path, window)
            conn.rollback()
        compared = seen - skipped
        if len(skipped) > COMPARE_PENDING_SHARE * len(compared):
            differences.insert(0, f"{TOO_MUCH_PENDING}: {len(skipped)} of {len(compared)}")
        return differences[:COMPARE_REPORT_LIMIT]

    def _compare_activity(self, conn: Connection, today_path: UsagePgRepository, w: _Window) -> list[str]:
        keys = sorted({m[1] for m in w.marks if m[0] == "session" and m[1]})
        files, _started = self._resolve(conn, keys)
        window = self._window(w.since, w.until)
        started_before = "" if w.until is None else " AND started_at < :until_end"
        touched = {
            r[0]
            for r in conn.execute(
                sa.text(
                    f"""
                    SELECT user_id FROM usage_activity_rows
                    WHERE session = ANY(CAST(:s AS text[])) AND day >= :since_day
                      AND (day <= :upper OR day = CAST((started_at AT TIME ZONE 'UTC') AS DATE)){started_before}
                    UNION
                    SELECT user_id FROM usage_session_summary
                    WHERE session_file = ANY(CAST(:s AS text[])) AND user_id IS NOT NULL{started_before}
                      AND CAST((GREATEST(started_at, COALESCE(ended_at, started_at)) AT TIME ZONE 'UTC') AS DATE)
                          >= :since_day
                    UNION
                    SELECT user_id FROM (
                        SELECT user_id, {_TURN_KEY} AS turn_key FROM usage_session_summary
                        WHERE session_file = ANY(CAST(:s AS text[])) AND user_id IS NOT NULL{started_before}
                    ) s
                    WHERE EXISTS (
                        SELECT 1 FROM usage_turn_days t
                        WHERE t.session_file = s.turn_key AND t.day >= :since_day AND t.day <= :upper
                    )
                    """
                ),
                {**window, "s": sorted(set(files) | set(keys))},
            ).fetchall()
        }
        ctes, params = today_path._active_session_days(w.since, until=w.until)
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
        tokens_mine = self._token_sums(conn, w.since, w.until, None, False)
        days_mine = self._activity_per(conn, w.since, w.until, "user_id, day")
        users = {r[0] for rows in (tokens_today, days_today, tokens_mine, days_mine) for r in rows}
        w.seen.update(("user", u) for u in users)
        w.skipped.update(("user", u) for u in users & touched)
        out = _differ(
            f"{w.label} tokens",
            {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in tokens_today if r[0] not in touched},
            {(r[0], r[1]): tuple(r[2:]) for r in tokens_mine if r[0] not in touched},
        )
        out += _differ(
            f"{w.label} person days",
            {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in days_today if r[0] not in touched},
            {(r[0], r[1]): tuple(int(v or 0) for v in r[2:]) for r in days_mine if r[0] not in touched},
        )
        if not touched:
            want = conn.execute(sa.text(f"WITH {ctes} {_ACTIVITY_BY_DAY}"), params).fetchall()
            out += _differ(
                f"{w.label} by day",
                {d["day"]: d for d in _activity_days(want)},
                {d["day"]: d for d in _activity_days(self._activity_per(conn, w.since, w.until, "day"))},
            )
        return out

    def _compare_sessions(self, conn: Connection, today_path: UsagePgRepository, w: _Window) -> list[str]:
        pending = {m[2] for m in w.marks if m[0] == "summary_day"}
        since_day = w.since.date()
        last = w.until or _today() + timedelta(days=36500)
        source_sql = _SUMMARIES_SINCE + ("" if w.until is None else " AND started_at < :until_end")
        source = conn.execute(
            sa.text(_SESSION_DAY_SELECT.format(source=source_sql)),
            {"since": w.since, "until_end": _until_end(last)},
        ).fetchall()
        stored = conn.execute(
            sa.text(f"SELECT {_SESSION_DAY_COLUMNS} FROM usage_session_days WHERE day >= :d AND day <= :u"),
            {"d": since_day, "u": last},
        ).fetchall()
        rows = {(r[0], r[1]) for r in (*source, *stored)}
        w.seen.update(("session", *k) for k in rows)
        w.skipped.update(("session", *k) for k in rows if k[1] in pending)
        out = _differ(
            f"{w.label} rows",
            {(r[0], r[1]): tuple(r[2:]) for r in source if r[1] not in pending},
            {(r[0], r[1]): tuple(r[2:]) for r in stored if r[1] not in pending},
        )
        out += _differ(
            f"{w.label} series",
            {d: v for d, v in today_path.adoption_sessions_series(since_day).items() if d not in pending and d <= last},
            {
                d: v
                for d, v in self._adoption_sessions_series(conn, since_day).items()
                if d not in pending and d <= last
            },
        )
        out += _differ(
            f"{w.label} person days",
            _keyed(today_path.adoption_session_days(w.since, last), pending),
            _keyed(self._adoption_session_days(conn, w.since, last), pending),
        )
        if w.until is None and not {d for d in pending if d >= since_day}:
            out += _differ(
                f"{w.label} kpis",
                _without(today_path.adoption_kpis(w.since), "distinct_skills"),
                _without(self._adoption_kpis(conn, w.since), "distinct_skills"),
            )
        return out

    def _compare_events(self, conn: Connection, today_path: UsagePgRepository, w: _Window) -> list[str]:
        since_day = w.since.date()
        last = w.until or _today() + timedelta(days=36500)
        out = _differ(
            f"{w.label} series",
            {d: v for d, v in today_path.adoption_events_series(since_day).items() if d <= last},
            {d: v for d, v in self._adoption_events_series(conn, since_day).items() if d <= last},
        )
        source_sql = _EVENTS_SINCE + ("" if w.until is None else " AND occurred_at < :until_end")
        in_window = "day >= :d AND day <= :u"
        for name, select, stored_sql in (
            ("people", _EVENT_DAY_SELECT, _events_now(in_window)),
            ("skills", _EVENT_SKILL_DAY_SELECT, _skills_now(in_window)),
        ):
            source = conn.execute(
                sa.text(select.format(source=source_sql)), {"since": w.since, "until_end": _until_end(last)}
            ).fetchall()
            stored = conn.execute(sa.text(stored_sql), {"d": since_day, "u": last}).fetchall()
            w.seen.update((f"event {name}", r[0], r[1]) for r in (*source, *stored))
            out += _differ(
                f"{w.label} {name}",
                {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in source},
                {(r[0], r[1]): tuple(int(v) for v in r[2:]) for r in stored},
            )
        if w.until is None:
            out += _differ(
                f"{w.label} distinct skills",
                {"distinct_skills": today_path.adoption_kpis(w.since)["distinct_skills"]},
                {"distinct_skills": self._adoption_kpis(conn, w.since)["distinct_skills"]},
            )
        return out


def split_coverage(differences: Sequence[str]) -> tuple[list[str], list[str]]:
    coverage = [d for d in differences if d.startswith(TOO_MUCH_PENDING)]
    return [d for d in differences if not d.startswith(TOO_MUCH_PENDING)], coverage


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
