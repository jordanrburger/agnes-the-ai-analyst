from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

OPEN = ("pending", "approving")
STALE_CLAIM = "interval '2 minutes'"


class ConnectionAccessRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, *, source_id: str, requested_by: str, session_id: str | None) -> tuple[dict[str, Any], bool]:
        existing = self.get_open(source_id, requested_by)
        if existing is not None:
            return existing, False
        request_id = "conreq_" + secrets.token_hex(8)
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    sa.text(
                        """INSERT INTO connection_access_requests (id, source_id, requested_by, session_id, status)
                           VALUES (:id, :source_id, :requested_by, :session_id, 'pending')"""
                    ),
                    {"id": request_id, "source_id": source_id, "requested_by": requested_by, "session_id": session_id},
                )
        except sa.exc.IntegrityError:
            row = self.get_open(source_id, requested_by)
            if row is not None:
                return row, False
            raise
        created = self.get(request_id)
        assert created is not None
        return created, True

    def get(self, request_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(sa.text("SELECT * FROM connection_access_requests WHERE id = :id"), {"id": request_id})
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def get_open(self, source_id: str, requested_by: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM connection_access_requests
                           WHERE source_id = :source_id AND requested_by = :requested_by
                             AND status IN ('pending', 'approving')"""
                    ),
                    {"source_id": source_id, "requested_by": requested_by},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def open_source_ids(self, requested_by: str) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT source_id FROM connection_access_requests
                       WHERE requested_by = :requested_by AND status IN ('pending', 'approving')"""
                ),
                {"requested_by": requested_by},
            ).all()
        return {str(row[0]) for row in rows}

    def claim(self, request_id: str, *, status: str, decided_by: str) -> dict[str, Any] | None:
        if status not in ("approving", "declined"):
            raise ValueError(f"invalid claim {status!r}")
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"""UPDATE connection_access_requests
                            SET status = :status, decided_by = :decided_by, decided_at = now()
                            WHERE id = :id AND (
                              status = 'pending'
                              OR (:status = 'approving' AND status = 'approving'
                                  AND decided_at < now() - {STALE_CLAIM})
                            )
                            RETURNING *"""
                    ),
                    {"id": request_id, "status": status, "decided_by": decided_by},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def finish(
        self, request_id: str, *, decided_by: str, claimed_at: Any, granted_group_id: str | None
    ) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """UPDATE connection_access_requests
                           SET status = 'approved', granted_group_id = :group_id, decided_at = now()
                           WHERE id = :id AND status = 'approving' AND decided_by = :decided_by
                             AND decided_at = :claimed_at
                           RETURNING *"""
                    ),
                    {
                        "id": request_id,
                        "decided_by": decided_by,
                        "group_id": granted_group_id,
                        "claimed_at": claimed_at,
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def release(self, request_id: str, decided_by: str, claimed_at: Any) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE connection_access_requests
                       SET status = 'pending', decided_by = NULL, decided_at = NULL
                       WHERE id = :id AND status = 'approving' AND decided_by = :decided_by
                         AND decided_at = :claimed_at"""
                ),
                {"id": request_id, "decided_by": decided_by, "claimed_at": claimed_at},
            )

    def granted_group_ids(self, source_id: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT granted_group_id FROM connection_access_requests
                       WHERE source_id = :source_id AND status = 'approved' AND granted_group_id IS NOT NULL
                       ORDER BY decided_at DESC"""
                ),
                {"source_id": source_id},
            ).all()
        return list(dict.fromkeys(str(row[0]) for row in rows))
