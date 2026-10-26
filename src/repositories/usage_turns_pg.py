"""Postgres repository for ``usage_turns`` — token usage at the assistant-turn
grain, across Claude Code sessions and every chat surface.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
There is deliberately no ``src/repositories/usage_turns.py`` DuckDB sibling:
the table landed after the DuckDB app-state backend was frozen, is registered
``PG``-only in :data:`src.repositories._REGISTRY`, and resolving it on a
DuckDB-backed instance raises
:class:`src.repositories.RequiresPostgresBackend` (translated to a typed
``501`` by ``app/main.py``). See ``docs/migrations.md`` -> "Adding a PG-only
feature (post-A3)". Reach it only through
``src.repositories.usage_turns_repo()``, never by instantiating this class.

This repository is deliberately narrow: it stores turns and answers four
questions about them (one session's rows, one session's cache totals, one
user's per-model totals, and a whole page of users' per-model totals). Cost is NOT computed here — pricing is a read-time
concern (``src/pricing.py``), so a price change re-prices history instead of
freezing yesterday's rate into a stored column.

Writers call :meth:`insert_batch` from paths that must not fail because
telemetry is unavailable, which is why the write is idempotent rather than
transactional across a session: re-inserting a turn already recorded is a
no-op, so a retry, a re-process, or an overlapping sweep all converge on the
same rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

#: Columns :meth:`insert_batch` writes, in statement order. ``extracted_at``
#: is omitted on purpose — it is the row's arrival stamp and belongs to the
#: database's clock, not to a caller that might be replaying old data.
_INSERT_COLUMNS: Sequence[str] = (
    "id",
    "session_file",
    "session_id",
    "user_id",
    "surface",
    "turn_uuid",
    "parent_uuid",
    "model",
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "occurred_at",
    "processor_version",
    "agent",
)

#: Defaults for the columns a caller may legitimately not know. They mirror
#: the table's own server defaults so a row written through this repository
#: and a row written by raw SQL are indistinguishable.
_INSERT_DEFAULTS: dict[str, Any] = {
    "session_id": None,
    "user_id": None,
    "surface": "claude_code",
    "parent_uuid": None,
    "model": None,
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_read_tokens": 0,
    "cache_creation_tokens": 0,
    "occurred_at": None,
    "processor_version": 0,
    "agent": None,
}

_INSERT_SQL = sa.text(
    f"INSERT INTO usage_turns ({', '.join(_INSERT_COLUMNS)}) "
    f"VALUES ({', '.join(f':{c}' for c in _INSERT_COLUMNS)}) ON CONFLICT (session_file, turn_uuid) DO NOTHING"
)

_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

_TURN_DAYS_LOCK_NAMESPACE = 6130

_TURN_DAYS_LOCK_KEYS_SQL = sa.text(
    "SELECT DISTINCT hashtext(f) AS k FROM unnest(CAST(:files AS text[])) AS f ORDER BY k"
)

_TURN_DAYS_DELETE_SQL = sa.text("DELETE FROM usage_turn_days WHERE session_file = ANY(CAST(:files AS text[]))")

TURN_DAY_AGGREGATES = (
    "CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day, COUNT(*) AS turns, COUNT(occurred_at) AS placed, "
    + ", ".join(f"SUM({c}) AS {c}" for c in _TOKEN_COLUMNS)
)

_TURN_DAYS_INSERT_SQL = sa.text(
    f"INSERT INTO usage_turn_days (session_file, user_id, day, turns, placed, {', '.join(_TOKEN_COLUMNS)}) "
    f"SELECT session_file, user_id, {TURN_DAY_AGGREGATES} "
    "FROM usage_turns WHERE session_file = ANY(CAST(:files AS text[])) GROUP BY 1, 2, 3"
)

_TURN_DAYS_NEXT_FILES_SQL = sa.text(
    "SELECT DISTINCT session_file FROM usage_turns WHERE session_file > :after ORDER BY session_file LIMIT :limit"
)

_TURN_DAYS_ORPHAN_FILES_SQL = sa.text(
    "SELECT DISTINCT d.session_file FROM usage_turn_days d "
    "WHERE NOT EXISTS (SELECT 1 FROM usage_turns t WHERE t.session_file = d.session_file)"
)


def refresh_turn_days_in(conn: sa.Connection, session_files: Iterable[str]) -> None:
    files = list({f for f in session_files if f})
    if not files:
        return
    for key in conn.execute(_TURN_DAYS_LOCK_KEYS_SQL, {"files": files}).scalars().all():
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(:ns, :key)"), {"ns": _TURN_DAYS_LOCK_NAMESPACE, "key": key})
    conn.execute(_TURN_DAYS_DELETE_SQL, {"files": files})
    conn.execute(_TURN_DAYS_INSERT_SQL, {"files": files})


def delete_turns_in(conn: sa.Connection, session_files: Sequence[str]) -> int:
    deleted = conn.execute(
        sa.text("DELETE FROM usage_turns WHERE session_file = ANY(CAST(:files AS text[]))"),
        {"files": list(session_files)},
    ).rowcount
    refresh_turn_days_in(conn, session_files)
    return deleted or 0


def _coerce_dt(value: Any) -> datetime | None:
    """Normalize a timestamp to a ``datetime``, accepting ISO-8601 text.

    The Claude Code processor reads the jsonl event ``timestamp`` verbatim —
    a string, usually with a trailing ``Z`` — while the chat manager passes a
    real ``datetime``. Normalizing in Python rather than letting the driver
    guess keeps both writers on one, testable behavior.
    """
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    raise TypeError(f"occurred_at must be a datetime or an ISO-8601 string, got {type(value).__name__}")


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    for key in ("occurred_at", "extracted_at"):
        if out.get(key) is not None:
            out[key] = out[key].isoformat()
    return out


class UsageTurnsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ------------------------------------------------------------------ write

    def insert_batch(self, rows: Iterable[dict[str, Any]]) -> int:
        """Store turns; returns how many were actually NEW.

        Keys are column names; only ``session_file`` and ``turn_uuid`` are
        required, everything else falls back to the column default. ``id`` is
        generated when absent.

        ``ON CONFLICT (session_file, turn_uuid) DO NOTHING`` makes this
        idempotent, and the return value is the count of rows the database
        actually inserted — not the length of ``rows`` — so a caller can tell
        "re-processed, nothing new" from "recorded 12 turns" without a second
        query. Duplicates WITHIN one batch collapse the same way.
        """
        materialized = [dict(r) for r in rows]
        if not materialized:
            return 0
        with self._engine.begin() as conn:
            inserted = self._insert(conn, materialized)
            refresh_turn_days_in(conn, [row["session_file"] for row in materialized])
            return inserted

    def supersede_for_session_file(
        self,
        session_file: str,
        rows: Iterable[dict[str, Any]],
        *,
        surface: str,
        processor_version: int,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        materialized = [dict(r) for r in rows]
        for row in materialized:
            if row.get("session_file") != session_file or not row.get("turn_uuid"):
                raise ValueError(f"every row must carry a 'turn_uuid' and session_file={session_file!r}")
            if row.get("surface", _INSERT_DEFAULTS["surface"]) != surface:
                raise ValueError(f"every row must be on surface {surface!r}")
        with self._engine.begin() as conn:
            elsewhere: set[str] = set()
            if user_id is not None:
                conn.execute(
                    sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
                    {"key": f"usage_turns:{user_id}"},
                )
                elsewhere = self._recorded_elsewhere(
                    conn, session_file, [row["turn_uuid"] for row in materialized], user_id=user_id, surface=surface
                )
            kept = [row for row in materialized if row["turn_uuid"] not in elsewhere]
            removed = conn.execute(
                sa.text(
                    "DELETE FROM usage_turns WHERE session_file = :session_file AND surface = :surface "
                    "AND ((processor_version < :processor_version AND turn_uuid <> ALL(CAST(:keep AS text[]))) "
                    "OR turn_uuid = ANY(CAST(:elsewhere AS text[]))) RETURNING 1"
                ),
                {
                    "session_file": session_file,
                    "surface": surface,
                    "processor_version": processor_version,
                    "keep": [row["turn_uuid"] for row in kept],
                    "elsewhere": sorted(elsewhere),
                },
            ).fetchall()
            inserted = self._insert(conn, kept)
            refresh_turn_days_in(conn, [session_file])
        return {"inserted": inserted, "removed": len(removed), "elsewhere": sorted(elsewhere)}

    def replace_for_session_file_in(
        self,
        conn: sa.Connection,
        session_file: str,
        rows: Iterable[dict[str, Any]],
        *,
        surface: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        materialized = [dict(r) for r in rows]
        for row in materialized:
            if row.get("session_file") != session_file or not row.get("turn_uuid"):
                raise ValueError(f"every row must carry a 'turn_uuid' and session_file={session_file!r}")
            if row.get("surface", _INSERT_DEFAULTS["surface"]) != surface:
                raise ValueError(f"every row must be on surface {surface!r}")
        elsewhere: set[str] = set()
        if user_id is not None:
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"usage_turns:{user_id}"})
            elsewhere = self._recorded_elsewhere(
                conn, session_file, [row["turn_uuid"] for row in materialized], user_id=user_id, surface=surface
            )
        removed = conn.execute(
            sa.text("DELETE FROM usage_turns WHERE session_file = :session_file RETURNING 1"),
            {"session_file": session_file},
        ).fetchall()
        inserted = self._insert(conn, [row for row in materialized if row["turn_uuid"] not in elsewhere])
        refresh_turn_days_in(conn, [session_file])
        return {"inserted": inserted, "removed": len(removed), "elsewhere": sorted(elsewhere)}

    def turns_recorded_elsewhere(
        self, session_file: str, turn_uuids: Iterable[str], *, user_id: str, surface: str
    ) -> set[str]:
        with self._engine.connect() as conn:
            return self._recorded_elsewhere(conn, session_file, list(turn_uuids), user_id=user_id, surface=surface)

    def _recorded_elsewhere(
        self, conn: sa.Connection, session_file: str, turn_uuids: list[str], *, user_id: str, surface: str
    ) -> set[str]:
        if not turn_uuids:
            return set()
        holders = conn.execute(
            sa.text(
                'SELECT turn_uuid, MIN(session_file COLLATE "C") FILTER (WHERE session_file <> :session_file) AS other, '
                "       BOOL_OR(session_file = :session_file) AS held_here "
                "FROM usage_turns WHERE user_id = :user_id AND surface = :surface "
                "AND turn_uuid = ANY(CAST(:turn_uuids AS text[])) GROUP BY turn_uuid"
            ),
            {"session_file": session_file, "user_id": user_id, "surface": surface, "turn_uuids": turn_uuids},
        ).all()
        return {
            turn_uuid
            for turn_uuid, other, held_here in holders
            if other is not None and (not held_here or other < session_file)
        }

    def _insert(self, conn: sa.Connection, materialized: list[dict[str, Any]]) -> int:
        params: list[dict[str, Any]] = []
        for row in materialized:
            if not row.get("session_file") or not row.get("turn_uuid"):
                raise ValueError("usage_turns rows require both 'session_file' and 'turn_uuid'")
            values = {**_INSERT_DEFAULTS, **row}
            values["id"] = row.get("id") or str(uuid4())
            values["occurred_at"] = _coerce_dt(values.get("occurred_at"))
            params.append({column: values[column] for column in _INSERT_COLUMNS})
        if not params:
            return 0
        return conn.execute(_INSERT_SQL, params).rowcount

    def delete_for_session_files(self, session_files: Sequence[str]) -> int:
        wanted = [f for f in dict.fromkeys(session_files) if f]
        if not wanted:
            return 0
        with self._engine.begin() as conn:
            return delete_turns_in(conn, wanted)

    def delete_for_user(self, user_id: str) -> int:
        if not user_id:
            return 0
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text(
                    "WITH d AS (DELETE FROM usage_turns WHERE user_id = :uid RETURNING session_file) "
                    "SELECT session_file, COUNT(*) FROM d GROUP BY session_file"
                ),
                {"uid": user_id},
            ).all()
            refresh_turn_days_in(conn, [row[0] for row in deleted])
        return sum(row[1] for row in deleted)

    def rebuild_turn_days(self, *, batch_size: int = 500) -> int:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")
        after = ""
        rebuilt = 0
        while True:
            with self._engine.connect() as conn:
                files = conn.execute(_TURN_DAYS_NEXT_FILES_SQL, {"after": after, "limit": batch_size}).scalars().all()
            if not files:
                break
            with self._engine.begin() as conn:
                refresh_turn_days_in(conn, files)
            rebuilt += len(files)
            after = files[-1]
        with self._engine.connect() as conn:
            orphans = conn.execute(_TURN_DAYS_ORPHAN_FILES_SQL).scalars().all()
        for start in range(0, len(orphans), batch_size):
            with self._engine.begin() as conn:
                refresh_turn_days_in(conn, orphans[start : start + batch_size])
        return rebuilt

    # ------------------------------------------------------------------- read

    def session_facts(self, session_files: Sequence[str]) -> dict[str, dict[str, Any]]:
        wanted = [f for f in dict.fromkeys(session_files) if f]
        if not wanted:
            return {}
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT session_file, BOOL_OR(surface = 'codex') AS codex, "
                        "COALESCE(SUM(input_tokens + output_tokens + cache_read_tokens + cache_creation_tokens) "
                        "FILTER (WHERE agent IS NOT NULL), 0) AS subagent_tokens "
                        "FROM usage_turns WHERE session_file = ANY(:files) GROUP BY session_file"
                    ),
                    {"files": wanted},
                )
                .mappings()
                .all()
            )
        return {
            r["session_file"]: {"codex": bool(r["codex"]), "subagent_tokens": int(r["subagent_tokens"])} for r in rows
        }

    def list_for_session_file(self, session_file: str) -> list[dict[str, Any]]:
        """Every recorded turn of one session, oldest first.

        Turns with no ``occurred_at`` sort last (they cannot be placed in the
        sequence); ``turn_uuid`` breaks ties so the order is stable across
        calls rather than dependent on physical row order.
        """
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT * FROM usage_turns WHERE session_file = :session_file "
                        "ORDER BY occurred_at ASC NULLS LAST, turn_uuid ASC"
                    ),
                    {"session_file": session_file},
                )
                .mappings()
                .all()
            )
        return [_decode_row(dict(r)) for r in rows]

    def cache_totals_for_session_file(self, session_file: str) -> dict[str, int]:
        """``{"cache_read_tokens": int, "cache_creation_tokens": int}`` for one
        session.

        A session with no turns reports measured zeros, not ``None`` — the
        chat-summary overlay adds this to a summary row for every session it
        renders, and a ``None`` there would poison the addition instead of
        saying "nothing cached".
        """
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens, "
                        "       COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens "
                        "FROM usage_turns WHERE session_file = :session_file"
                    ),
                    {"session_file": session_file},
                )
                .mappings()
                .one()
            )
        return {
            "cache_read_tokens": int(row["cache_read_tokens"]),
            "cache_creation_tokens": int(row["cache_creation_tokens"]),
        }

    def totals_for_user(
        self, user_id: str | None, since_days: int | None = None, *, since: datetime | None = None
    ) -> dict[str, Any]:
        """Token totals plus a per-model breakdown.

        ``user_id=None`` means instance-wide (admin surfaces only — the
        caller is responsible for having established that). ``since_days``
        windows on ``occurred_at``; a turn with no timestamp cannot be placed
        in time, so a windowed read drops it rather than counting it as
        "now". Both are visible in the all-time read.

        Returns::

            {"input_tokens": …, "output_tokens": …, "cache_read_tokens": …,
             "cache_creation_tokens": …, "turns": …,
             "by_model": [{"model": …, <the four token sums>, "turns": …}, …]}

        ``by_model`` is ordered by total tokens descending, so the row that
        dominates the bill reads first; a turn whose model was never recorded
        groups under ``model=None`` and still counts in the headline totals.
        """
        where = ["TRUE"]
        params: dict[str, Any] = {}
        if user_id is not None:
            where.append("user_id = :user_id")
            params["user_id"] = user_id
        # ``since`` is the caller's own boundary (the Activity center passes
        # its calendar-day ``period_start``); ``since_days`` alone keeps the
        # rolling cutoff for older callers.
        if since is not None:
            where.append("occurred_at >= :since")
            params["since"] = since
        elif since_days is not None:
            where.append("occurred_at >= :since")
            params["since"] = datetime.now(UTC) - timedelta(days=since_days)
        clause = " AND ".join(where)

        sums = ", ".join(f"COALESCE(SUM({c}), 0) AS {c}" for c in _TOKEN_COLUMNS)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT model, {sums}, COUNT(*) AS turns FROM usage_turns "
                        f"WHERE {clause} GROUP BY model "
                        "ORDER BY (COALESCE(SUM(input_tokens), 0) + COALESCE(SUM(output_tokens), 0) "
                        "+ COALESCE(SUM(cache_read_tokens), 0) + COALESCE(SUM(cache_creation_tokens), 0)) DESC, "
                        "model ASC NULLS LAST"
                    ),
                    params,
                )
                .mappings()
                .all()
            )

        by_model = [
            {"model": r["model"], **{c: int(r[c]) for c in _TOKEN_COLUMNS}, "turns": int(r["turns"])} for r in rows
        ]
        totals: dict[str, Any] = {c: sum(m[c] for m in by_model) for c in _TOKEN_COLUMNS}
        totals["turns"] = sum(m["turns"] for m in by_model)
        totals["by_model"] = by_model
        return totals

    def totals_by_model_for_users(self, since: datetime, user_ids: Sequence[str]) -> list[dict[str, Any]]:
        """Per-``(user, model)`` token sums for a whole page of users, in ONE
        query.

        The bulk twin of :meth:`totals_for_user`'s ``by_model``, and it exists
        for the same reason the summary side grew
        ``tokens_by_model_for_users``: the adoption leaderboard prices up to
        100 rows at a time, and one read per row is what made that page slow
        enough to be a review finding. Same window semantics as
        :meth:`totals_for_user` — ``occurred_at``, so a turn with no timestamp
        cannot be placed in the window and is dropped rather than counted as
        "now" — and the same ``model=None`` grouping for a turn whose model was
        never recorded.

        Takes an absolute ``since`` rather than ``since_days`` because the
        caller (``app/services/usage_stats.costs_for_users``) already holds
        one, and re-deriving it here would let the two reads it reconciles
        disagree about where the window starts by however long the page took.

        Returns one row per ``(user_id, model)`` pair::

            [{"user_id": …, "model": …, "input_tokens": …, "output_tokens": …,
              "cache_read_tokens": …, "cache_creation_tokens": …, "turns": …}]

        Unordered: the caller groups by user and prices each model group, so
        row order carries no meaning. An empty ``user_ids`` returns ``[]``
        without querying — an empty page must never become an unfiltered scan.
        """
        if not user_ids:
            return []
        sums = ", ".join(f"COALESCE(SUM({c}), 0) AS {c}" for c in _TOKEN_COLUMNS)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT user_id, model, {sums}, COUNT(*) AS turns FROM usage_turns "
                        "WHERE occurred_at >= :since AND user_id IN :uids "
                        "GROUP BY user_id, model"
                    ).bindparams(sa.bindparam("uids", expanding=True)),
                    {"since": since, "uids": list(user_ids)},
                )
                .mappings()
                .all()
            )
        return [
            {
                "user_id": r["user_id"],
                "model": r["model"],
                **{c: int(r[c]) for c in _TOKEN_COLUMNS},
                "turns": int(r["turns"]),
            }
            for r in rows
        ]
