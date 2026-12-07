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

Cost is NOT computed here: pricing is a read-time
concern (``src/pricing.py``), so a price change re-prices history instead of
freezing yesterday's rate into a stored column.

Writers call :meth:`insert_batch` from paths that must not fail because
telemetry is unavailable, which is why the write is idempotent rather than
transactional across a session: re-inserting a turn already recorded is a
no-op, so a retry, a re-process, or an overlapping sweep all converge on the
same rows.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.llm_pricing import crosses_long_prompt, lowest_long_prompt_tokens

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
    "long_prompt",
    "prompts",
)

CLAUDE_CODE_SURFACE = "claude_code"

#: Defaults for the columns a caller may legitimately not know. They mirror
#: the table's own server defaults so a row written through this repository
#: and a row written by raw SQL are indistinguishable.
_INSERT_DEFAULTS: dict[str, Any] = {
    "session_id": None,
    "user_id": None,
    "surface": CLAUDE_CODE_SURFACE,
    "parent_uuid": None,
    "model": None,
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_read_tokens": 0,
    "cache_creation_tokens": 0,
    "occurred_at": None,
    "processor_version": 0,
    "agent": None,
    "prompts": None,
}

_INSERT_SQL = sa.text(
    f"INSERT INTO usage_turns ({', '.join(_INSERT_COLUMNS)}) "
    f"VALUES ({', '.join(f':{c}' for c in _INSERT_COLUMNS)}) ON CONFLICT (session_file, turn_uuid) DO NOTHING"
)

_PROMPTS_UPDATE_SQL = sa.text(
    "UPDATE usage_turns u SET prompts = v.prompts "
    "FROM unnest(CAST(:files AS text[]), CAST(:turn_uuids AS text[]), CAST(:prompts AS integer[])) "
    "AS v(session_file, turn_uuid, prompts) "
    "WHERE u.session_file = v.session_file AND u.turn_uuid = v.turn_uuid AND u.prompts IS DISTINCT FROM v.prompts"
)

_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")

_TURN_DAYS_LOCK_NAMESPACE = 6130

_TURN_DAYS_LOCK_KEYS_SQL = sa.text(
    "SELECT DISTINCT hashtext(f) AS k FROM unnest(CAST(:files AS text[])) AS f ORDER BY k"
)

_TURN_DAYS_DELETE_SQL = sa.text("DELETE FROM usage_turn_days WHERE session_file = ANY(CAST(:files AS text[]))")

LONG_PROMPT_TOKEN_COLUMNS = tuple(f"long_prompt_{c}" for c in _TOKEN_COLUMNS)


LONG_PROMPT_AGGREGATES = ", ".join(
    f"SUM(CASE WHEN long_prompt THEN {c} ELSE 0 END) AS {long_c}"
    for c, long_c in zip(_TOKEN_COLUMNS, LONG_PROMPT_TOKEN_COLUMNS, strict=True)
)

TURN_DAY_AGGREGATES = (
    "CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day, COUNT(*) AS turns, COUNT(occurred_at) AS placed, "
    + ", ".join(f"SUM({c}) AS {c}" for c in _TOKEN_COLUMNS)
    + ", "
    + LONG_PROMPT_AGGREGATES
    + ", CASE WHEN COUNT(prompts) = COUNT(*) THEN SUM(prompts) END AS prompts"
)

_TURN_DAYS_INSERT_SQL = sa.text(
    "INSERT INTO usage_turn_days (session_file, user_id, model, day, turns, placed, "
    f"{', '.join(_TOKEN_COLUMNS + LONG_PROMPT_TOKEN_COLUMNS)}, prompts) "
    f"SELECT session_file, user_id, COALESCE(model, ''), {TURN_DAY_AGGREGATES} "
    "FROM usage_turns WHERE session_file = ANY(CAST(:files AS text[])) GROUP BY 1, 2, 3, 4"
)

_TURN_DAYS_NEXT_FILES_SQL = sa.text(
    "SELECT DISTINCT session_file FROM usage_turns WHERE session_file > :after ORDER BY session_file LIMIT :limit"
)

_TURN_ROLLUP_MARKER = "usage_turn_days_complete"

_TURN_FILES_WITHOUT_ROLLUP_SLICE_SQL = sa.text(
    "SELECT session_file, EXISTS (SELECT 1 FROM usage_turn_days d WHERE d.session_file = f.session_file) AS rolled "
    "FROM (SELECT DISTINCT session_file FROM usage_turns WHERE session_file > :after "
    "ORDER BY session_file LIMIT :limit) f ORDER BY session_file"
)

_TURN_DAYS_UNMODELLED_FILES_SQL = sa.text(
    "SELECT DISTINCT session_file FROM usage_turn_days WHERE model IS NULL ORDER BY session_file LIMIT :limit"
)

_TURN_DAYS_HEAL_BATCH = 100

_TURN_DAYS_ORPHAN_FILES_SQL = sa.text(
    "SELECT DISTINCT d.session_file FROM usage_turn_days d "
    "WHERE NOT EXISTS (SELECT 1 FROM usage_turns t WHERE t.session_file = d.session_file)"
)


def _long_prompt_call(row: Mapping[str, Any]) -> bool:
    return row["surface"] == CLAUDE_CODE_SURFACE and crosses_long_prompt(
        row["model"],
        input_tokens=int(row["input_tokens"] or 0),
        cache_read_tokens=int(row["cache_read_tokens"] or 0),
        cache_creation_tokens=int(row["cache_creation_tokens"] or 0),
    )


def refresh_long_prompt_flags_in(conn: sa.Connection, session_files: Sequence[str]) -> None:
    lowest = lowest_long_prompt_tokens()
    rows = conn.execute(
        sa.text(
            "SELECT id, surface, model, input_tokens, cache_read_tokens, cache_creation_tokens, long_prompt "
            "FROM usage_turns WHERE session_file = ANY(CAST(:files AS text[])) AND (long_prompt OR "
            "input_tokens + cache_read_tokens + cache_creation_tokens > :lowest)"
        ),
        {"files": list(session_files), "lowest": -1 if lowest is None else lowest},
    ).mappings()
    changed = [{"id": r["id"], "flag": not r["long_prompt"]} for r in rows if _long_prompt_call(r) != r["long_prompt"]]
    if changed:
        conn.execute(sa.text("UPDATE usage_turns SET long_prompt = :flag WHERE id = :id"), changed)


def refresh_turn_days_in(conn: sa.Connection, session_files: Iterable[str]) -> None:
    wanted = {f for f in session_files if f}
    if not wanted:
        return
    wanted.update(conn.execute(_TURN_DAYS_UNMODELLED_FILES_SQL, {"limit": _TURN_DAYS_HEAL_BATCH}).scalars())
    files = list(wanted)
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
        since: datetime | None = None,
        recheck: Iterable[str] = (),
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
                conn,
                session_file,
                [row["turn_uuid"] for row in materialized] + list(recheck),
                user_id=user_id,
                surface=surface,
            )
        window = " AND occurred_at >= :since" if since else ""
        removed = conn.execute(
            sa.text("DELETE FROM usage_turns WHERE session_file = :session_file" + window + " RETURNING 1"),
            {"session_file": session_file, "since": since},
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
            values["long_prompt"] = _long_prompt_call(values)
            params.append({column: values[column] for column in _INSERT_COLUMNS})
        if not params:
            return 0
        inserted = conn.execute(_INSERT_SQL, params).rowcount
        if inserted == len(params):
            return inserted
        counted = {
            (row["session_file"], row["turn_uuid"]): row["prompts"]
            for row in reversed(params)
            if row["prompts"] is not None
        }
        if counted:
            conn.execute(
                _PROMPTS_UPDATE_SQL,
                {
                    "files": [key[0] for key in counted],
                    "turn_uuids": [key[1] for key in counted],
                    "prompts": list(counted.values()),
                },
            )
        return inserted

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

    def turn_rollup_complete(self) -> bool:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT items_extracted FROM session_processor_state "
                    "WHERE processor_name = :p AND session_file = '__rollup__'"
                ),
                {"p": _TURN_ROLLUP_MARKER},
            ).fetchone()
        return bool(row and row[0])

    def mark_turn_rollup_complete(self) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO session_processor_state
                        (processor_name, session_file, username, processed_at, items_extracted)
                    VALUES (:p, '__rollup__', 'system', :now, 1)
                    ON CONFLICT (processor_name, session_file) DO UPDATE SET
                        processed_at = EXCLUDED.processed_at,
                        items_extracted = 1
                    """
                ),
                {"p": _TURN_ROLLUP_MARKER, "now": datetime.now(UTC)},
            )

    def roll_up_files(self, session_files: Sequence[str], *, batch_size: int = 500) -> int:
        files = [f for f in dict.fromkeys(session_files) if f]
        for start in range(0, len(files), batch_size):
            batch = files[start : start + batch_size]
            with self._engine.begin() as conn:
                refresh_long_prompt_flags_in(conn, batch)
                refresh_turn_days_in(conn, batch)
        return len(files)

    def turn_files_without_rollup(self, after: str, limit: int) -> tuple[list[str], str | None]:
        with self._engine.connect() as conn:
            rows = conn.execute(_TURN_FILES_WITHOUT_ROLLUP_SLICE_SQL, {"after": after, "limit": limit}).all()
        if not rows:
            return [], None
        missing = [row[0] for row in rows if not row[1]]
        return missing, rows[-1][0] if len(rows) >= limit else None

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
                refresh_long_prompt_flags_in(conn, files)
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
