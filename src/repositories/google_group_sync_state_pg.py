"""Postgres repository for ``google_group_sync_state`` — when each user's
Google Workspace groups were last synced (migration
``0175_google_group_sync_state``).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
No DuckDB sibling; resolving ``google_group_sync_state_repo()`` on a DuckDB
instance raises ``RequiresPostgresBackend``, which the only caller
(``app/auth/group_resync.py``) treats as "feature off". Reach this repo only
through that factory.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class GoogleGroupSyncStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT user_id, attempted_at, synced_at, last_outcome "
                    "FROM google_group_sync_state WHERE user_id = :u"
                ),
                {"u": user_id},
            ).first()
        if row is None:
            return None
        return {"user_id": row[0], "attempted_at": row[1], "synced_at": row[2], "last_outcome": row[3]}

    @contextmanager
    def serialized(self, user_id: str) -> Iterator[None]:
        """Hold a transaction-scoped advisory lock for ``user_id`` for the
        duration of the block, so two syncs of the same user — any thread,
        any replica — run their fetch + write one after the other.

        The lock lives on its own pooled connection and is released when that
        transaction ends; the block's own reads and writes go through other
        connections (the repositories open their own), which is fine because
        the lock only orders syncs against each other. Never nest two
        ``serialized`` blocks for the same user: the second would wait on a
        different connection for the first and deadlock.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"google_group_sync:{user_id}"},
            )
            yield

    def claim(self, user_id: str, min_age_seconds: float) -> bool:
        """Stamp ``attempted_at = now`` iff the previous attempt is older than
        ``min_age_seconds`` (or there is none). Returns whether this caller won.

        One statement, so two replicas (or two threads) racing for the same
        user cannot both win — the loser sees no row come back.
        """
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    """
                    INSERT INTO google_group_sync_state (user_id, attempted_at)
                    VALUES (:u, current_timestamp)
                    ON CONFLICT (user_id) DO UPDATE
                      SET attempted_at = current_timestamp
                      WHERE google_group_sync_state.attempted_at IS NULL
                         OR google_group_sync_state.attempted_at
                            < current_timestamp - make_interval(secs => :age)
                    RETURNING user_id
                    """
                ),
                {"u": user_id, "age": float(min_age_seconds)},
            ).first()
        return row is not None

    def record(self, user_id: str, outcome: str, *, applied: bool) -> None:
        """Record the outcome of an attempt. ``synced_at`` moves only when the
        sync applied; ``attempted_at`` always does."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO google_group_sync_state (user_id, attempted_at, synced_at, last_outcome)
                    VALUES (:u, current_timestamp, CASE WHEN :applied THEN current_timestamp END, :o)
                    ON CONFLICT (user_id) DO UPDATE
                      SET attempted_at = current_timestamp,
                          synced_at = CASE WHEN :applied THEN current_timestamp
                                           ELSE google_group_sync_state.synced_at END,
                          last_outcome = :o
                    """
                ),
                {"u": user_id, "o": outcome, "applied": bool(applied)},
            )
