"""Named filter sets for the sessions browser — Postgres-only (A3).

No DuckDB sibling by design: ``session_saved_views`` is new app-state, and
the PG-first ratchet says new app-state is Postgres-only. Resolving this repo
on the frozen DuckDB backend raises ``RequiresPostgresBackend``, which the
app-wide handler turns into a typed ``501`` — the page hides the control when
it sees one, the same way it hides the annotation filters.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class SavedViewLimitReached(Exception):
    """This user already holds the maximum number of saved views."""


class SessionSavedViewsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    @staticmethod
    def _row(r: Any) -> dict[str, Any]:
        query = r[3]
        if isinstance(query, str):
            try:
                query = json.loads(query)
            except (ValueError, TypeError):
                query = None
        return {
            "id": r[0],
            "user_id": r[1],
            "name": r[2],
            "query": query if isinstance(query, dict) else {},
            "created_at": r[4].isoformat() if r[4] else None,
            "updated_at": r[5].isoformat() if r[5] else None,
        }

    _SELECT = (
        "SELECT id, user_id, name, query, created_at, updated_at FROM session_saved_views"
    )

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(f"{self._SELECT} WHERE user_id = :u ORDER BY name ASC"),
                {"u": user_id},
            ).all()
        return [self._row(r) for r in rows]

    def count_for_user(self, user_id: str) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(
                    sa.text("SELECT COUNT(*) FROM session_saved_views WHERE user_id = :u"),
                    {"u": user_id},
                ).scalar()
                or 0
            )

    def upsert(self, user_id: str, name: str, query: dict[str, Any], *, limit: int) -> dict[str, Any]:
        """Store this filter set under this name, replacing one of the same name.

        The cap rides INSIDE the insert rather than in a count before it, so
        the ordinary case cannot slip through a gap between two round trips.
        It is a guardrail on how long a dropdown may get, not an invariant:
        two genuinely concurrent saves by one user can still each see 99 under
        READ COMMITTED and both land. One view over the line is not worth a
        serializable transaction or a lock.
        """
        view_id = str(uuid.uuid4())
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "INSERT INTO session_saved_views (id, user_id, name, query) "
                    "SELECT CAST(:id AS VARCHAR), CAST(:u AS VARCHAR), "
                    "       CAST(:n AS VARCHAR), CAST(:q AS JSON) "
                    # A name that already exists is a replacement, not an
                    # addition, so it is exempt from the cap — otherwise a
                    # user at the limit could no longer edit the views they
                    # have, only delete them.
                    "WHERE (SELECT COUNT(*) FROM session_saved_views WHERE user_id = :u) < :lim "
                    "   OR EXISTS (SELECT 1 FROM session_saved_views WHERE user_id = :u AND name = :n) "
                    "ON CONFLICT (user_id, name) DO UPDATE SET "
                    "  query = EXCLUDED.query, updated_at = CURRENT_TIMESTAMP "
                    "RETURNING id, user_id, name, query, created_at, updated_at"
                ),
                {"id": view_id, "u": user_id, "n": name, "q": json.dumps(query), "lim": limit},
            ).first()
        if row is None:
            raise SavedViewLimitReached(name)
        return self._row(row)

    def delete(self, user_id: str, view_id: str) -> bool:
        with self._engine.begin() as conn:
            row = conn.execute(
                sa.text(
                    "DELETE FROM session_saved_views WHERE id = :id AND user_id = :u RETURNING 1"
                ),
                {"id": view_id, "u": user_id},
            ).first()
        return row is not None
