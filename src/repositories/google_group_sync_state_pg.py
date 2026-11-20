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

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

PER_USER_OUTCOMES = ("unavailable:user_not_found",)
_PER_USER_SQL = ", ".join(f"'{outcome}'" for outcome in PER_USER_OUTCOMES)


class GoogleGroupSyncStatePgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get(self, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = conn.execute(
                sa.text(
                    "SELECT user_id, attempted_at, synced_at, last_outcome, google_sign_in "
                    "FROM google_group_sync_state WHERE user_id = :u"
                ),
                {"u": user_id},
            ).first()
        if row is None:
            return None
        return {
            "user_id": row[0],
            "attempted_at": row[1],
            "synced_at": row[2],
            "last_outcome": row[3],
            "google_sign_in": bool(row[4]),
        }

    def db_now(self) -> datetime:
        """The database clock — the one clock every replica shares, used to
        stamp when a fetch started so snapshots can be ordered."""
        with self._engine.connect() as conn:
            return conn.execute(sa.text("SELECT clock_timestamp()")).scalar_one()

    def apply_snapshot(self, user_id: str, group_ids: list[str], fetch_started_at: datetime, added_by: str) -> bool:
        """Replace ``user_id``'s ``google_sync`` memberships with ``group_ids``
        unless a snapshot whose fetch started LATER is already applied.

        Returns whether it wrote. One transaction on one connection: the state
        row is locked (``FOR UPDATE``), compared, and the memberships replaced
        before it commits, so two writers for the same user are ordered by
        their fetch start, not by who finished the network call last. The row
        lock is held only for these few statements, never across the Admin
        SDK call. Same DELETE + INSERT as
        ``UserGroupMembersPgRepository.replace_synced_groups``.
        """
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO google_group_sync_state (user_id) VALUES (:u) ON CONFLICT (user_id) DO NOTHING"),
                {"u": user_id},
            )
            current = conn.execute(
                sa.text("SELECT applied_fetch_at FROM google_group_sync_state WHERE user_id = :u FOR UPDATE"),
                {"u": user_id},
            ).scalar_one()
            if current is not None and current > fetch_started_at:
                return False
            conn.execute(
                sa.text(
                    "DELETE FROM user_group_members WHERE user_id = :u AND source = 'google_sync' "
                    "AND group_id NOT IN (SELECT id FROM user_groups WHERE owner_id IS NOT NULL)"
                ),
                {"u": user_id},
            )
            for group_id in group_ids:
                conn.execute(
                    sa.text(
                        """INSERT INTO user_group_members (user_id, group_id, source, added_by)
                           SELECT :u, id, 'google_sync', :b FROM user_groups WHERE id = :g AND owner_id IS NULL
                           ON CONFLICT (user_id, group_id) DO NOTHING"""
                    ),
                    {"u": user_id, "g": group_id, "b": added_by},
                )
            conn.execute(
                sa.text("UPDATE google_group_sync_state SET applied_fetch_at = :f WHERE user_id = :u"),
                {"u": user_id, "f": fetch_started_at},
            )
        return True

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

    def mark_google_sign_in(self, user_id: str) -> None:
        """Set the Google-sign-in provenance flag without touching the clock."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO google_group_sync_state (user_id, google_sign_in) VALUES (:u, TRUE)
                       ON CONFLICT (user_id) DO UPDATE SET google_sign_in = TRUE"""
                ),
                {"u": user_id},
            )

    def record(self, user_id: str, outcome: str, *, applied: bool, google_sign_in: bool = False) -> None:
        """Record the outcome of an attempt. ``synced_at`` moves only when the
        sync applied; ``attempted_at`` always does. ``google_sign_in`` only
        ever turns the provenance flag ON (a Google OAuth sign-in); nothing
        here turns it off."""
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO google_group_sync_state
                      (user_id, attempted_at, synced_at, last_outcome, google_sign_in)
                    VALUES (:u, current_timestamp, CASE WHEN :applied THEN current_timestamp END, :o, :g)
                    ON CONFLICT (user_id) DO UPDATE
                      SET attempted_at = current_timestamp,
                          synced_at = CASE WHEN :applied THEN current_timestamp
                                           ELSE google_group_sync_state.synced_at END,
                          last_outcome = :o,
                          google_sign_in = google_group_sync_state.google_sign_in OR :g
                    """
                ),
                {"u": user_id, "o": outcome, "applied": bool(applied), "g": bool(google_sign_in)},
            )

    def stats(self) -> dict[str, Any]:
        with self._engine.connect() as conn:
            totals = (
                conn.execute(
                    sa.text(
                        "SELECT count(*) FILTER (WHERE synced_at IS NOT NULL) AS synced_users, "
                        "max(synced_at) AS last_success_at FROM google_group_sync_state"
                    )
                )
                .mappings()
                .one()
            )
            failure = (
                conn.execute(
                    sa.text(
                        "SELECT attempted_at, last_outcome FROM google_group_sync_state "
                        f"WHERE last_outcome LIKE 'unavailable:%' AND last_outcome NOT IN ({_PER_USER_SQL}) "
                        "AND attempted_at IS NOT NULL "
                        "ORDER BY attempted_at DESC LIMIT 1"
                    )
                )
                .mappings()
                .first()
            )
        return {
            "synced_users": int(totals["synced_users"] or 0),
            "last_success_at": totals["last_success_at"],
            "last_failure_at": failure["attempted_at"] if failure else None,
            "last_failure_outcome": failure["last_outcome"] if failure else None,
        }

    def membership_count(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT count(*) FROM user_group_members WHERE source = 'google_sync'")
                ).scalar_one()
            )

    def purge_memberships(self) -> int:
        with self._engine.begin() as conn:
            removed = conn.execute(sa.text("DELETE FROM user_group_members WHERE source = 'google_sync'")).rowcount
            conn.execute(
                sa.text(
                    "INSERT INTO google_group_sync_state (user_id, applied_fetch_at) "
                    "SELECT id, clock_timestamp() FROM users "
                    "ON CONFLICT (user_id) DO UPDATE "
                    "SET applied_fetch_at = EXCLUDED.applied_fetch_at, attempted_at = NULL"
                )
            )
        return int(removed or 0)
