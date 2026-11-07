from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

DECISIONS = frozenset({"approved", "declined"})


class ConnectionAccessRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(self, *, source_id: str, requested_by: str, session_id: str | None) -> tuple[dict[str, Any], bool]:
        existing = self.get_pending(source_id, requested_by)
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
            row = self.get_pending(source_id, requested_by)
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

    def get_pending(self, source_id: str, requested_by: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """SELECT * FROM connection_access_requests
                           WHERE source_id = :source_id AND requested_by = :requested_by AND status = 'pending'"""
                    ),
                    {"source_id": source_id, "requested_by": requested_by},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def pending_source_ids(self, requested_by: str) -> set[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    """SELECT source_id FROM connection_access_requests
                       WHERE requested_by = :requested_by AND status = 'pending'"""
                ),
                {"requested_by": requested_by},
            ).all()
        return {str(row[0]) for row in rows}

    def decide(
        self, request_id: str, *, status: str, decided_by: str, granted_group_id: str | None = None
    ) -> dict[str, Any] | None:
        if status not in DECISIONS:
            raise ValueError(f"invalid decision {status!r}")
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """UPDATE connection_access_requests
                           SET status = :status, decided_by = :decided_by, decided_at = now(),
                               granted_group_id = :granted_group_id
                           WHERE id = :id AND status = 'pending'
                           RETURNING *"""
                    ),
                    {
                        "id": request_id,
                        "status": status,
                        "decided_by": decided_by,
                        "granted_group_id": granted_group_id,
                    },
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def record_group(self, request_id: str, group_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE connection_access_requests SET granted_group_id = :group_id WHERE id = :id"),
                {"id": request_id, "group_id": group_id},
            )

    def reopen(self, request_id: str, decided_by: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE connection_access_requests
                       SET status = 'pending', decided_by = NULL, decided_at = NULL, granted_group_id = NULL
                       WHERE id = :id AND status = 'approved' AND decided_by = :decided_by"""
                ),
                {"id": request_id, "decided_by": decided_by},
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
