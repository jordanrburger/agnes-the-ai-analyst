from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "t.id, t.artifact_id, t.from_user_id, t.to_user_id, t.message, t.status, t.close_reason, "
    "t.created_at, t.decided_at, t.decided_by"
)
_STATUSES = frozenset({"accepted", "declined", "cancelled", "superseded"})


class ArtifactOwnershipTransfersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self, conn: Connection, *, artifact_id: str, from_user_id: str, to_user_id: str, message: str
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_ownership_transfers (id, artifact_id, from_user_id, to_user_id, message, status) "
                    "VALUES (:id, :aid, :frm, :to, :msg, 'pending') ON CONFLICT (artifact_id) WHERE status = 'pending' "
                    "DO NOTHING RETURNING id, artifact_id, from_user_id, to_user_id, message, status, close_reason, "
                    "created_at, decided_at, decided_by"
                ),
                {
                    "id": secrets.token_hex(16),
                    "aid": artifact_id,
                    "frm": from_user_id,
                    "to": to_user_id,
                    "msg": message,
                },
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def _fetch_one(self, sql: str, params: dict[str, Any], conn: Connection | None) -> dict[str, Any] | None:
        stmt = sa.text(sql)
        if conn is not None:
            row = conn.execute(stmt, params).mappings().first()
        else:
            with self._engine.connect() as c:
                row = c.execute(stmt, params).mappings().first()
        return dict(row) if row else None

    def get(self, transfer_id: str, *, conn: Connection | None = None) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_ownership_transfers t WHERE t.id = :id", {"id": transfer_id}, conn
        )

    def get_for_update(self, conn: Connection, transfer_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_ownership_transfers t WHERE t.id = :id FOR UPDATE",
            {"id": transfer_id},
            conn,
        )

    def pending_for_artifact(self, conn: Connection | None, artifact_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_ownership_transfers t "
            "WHERE t.artifact_id = :aid AND t.status = 'pending'",
            {"aid": artifact_id},
            conn,
        )

    def pending_ids_for_artifact(self, artifact_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM artifact_ownership_transfers "
                        "WHERE artifact_id = :aid AND status = 'pending' ORDER BY created_at, id"
                    ),
                    {"aid": artifact_id},
                ).scalars()
            )

    def transition(
        self,
        conn: Connection,
        transfer_id: str,
        *,
        to: str,
        decided_by: str | None,
        close_reason: str | None = None,
        from_status: str = "pending",
    ) -> bool:
        if to not in _STATUSES:
            raise ValueError(f"unknown ownership transfer status: {to}")
        return (
            conn.execute(
                sa.text(
                    "UPDATE artifact_ownership_transfers SET status = :to, decided_at = now(), "
                    "decided_by = :by, close_reason = :reason "
                    "WHERE id = :id AND status = :frm RETURNING 1"
                ),
                {"id": transfer_id, "to": to, "by": decided_by, "reason": close_reason, "frm": from_status},
            ).first()
            is not None
        )

    def supersede_pending_in(self, conn: Connection, artifact_id: str, except_id: str | None, reason: str) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE artifact_ownership_transfers SET status = 'superseded', decided_at = now(), "
                    "decided_by = NULL, close_reason = :reason "
                    "WHERE artifact_id = :aid AND status = 'pending' "
                    "AND (CAST(:except AS text) IS NULL OR id <> :except) RETURNING id"
                ),
                {"aid": artifact_id, "except": except_id, "reason": reason},
            ).scalars()
        )

    def cancel_pending_for_artifact_in(self, conn: Connection, artifact_id: str, reason: str) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE artifact_ownership_transfers SET status = 'cancelled', decided_at = now(), "
                    "decided_by = NULL, close_reason = :reason "
                    "WHERE artifact_id = :aid AND status = 'pending' RETURNING id"
                ),
                {"aid": artifact_id, "reason": reason},
            ).scalars()
        )

    def cancel_pending_for_user_in(self, conn: Connection, user_id: str, reason: str) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE artifact_ownership_transfers SET status = 'cancelled', decided_at = now(), "
                    "decided_by = NULL, close_reason = :reason "
                    "WHERE status = 'pending' AND (to_user_id = :uid OR from_user_id = :uid) RETURNING id"
                ),
                {"uid": user_id, "reason": reason},
            ).scalars()
        )

    def list_pending(
        self,
        *,
        to_user_id: str | None = None,
        from_user_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        if to_user_id is None and from_user_id is None:
            raise ValueError("list_pending needs to_user_id or from_user_id")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_ownership_transfers t WHERE t.status = 'pending' "
                        "AND (CAST(:to AS text) IS NULL OR t.to_user_id = :to) "
                        "AND (CAST(:frm AS text) IS NULL OR t.from_user_id = :frm) "
                        "ORDER BY t.created_at DESC, t.id LIMIT :limit OFFSET :offset"
                    ),
                    {"to": to_user_id, "frm": from_user_id, "limit": limit, "offset": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]
