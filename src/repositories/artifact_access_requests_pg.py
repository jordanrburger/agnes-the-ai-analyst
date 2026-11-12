from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_TERMINAL = frozenset({"approved", "declined", "resolved", "cancelled"})
_COLUMNS = (
    "r.id, r.artifact_id, r.requester_user_id, r.message, r.status, r.created_at, "
    "r.decided_at, r.decided_by, r.granted_level"
)


class ArtifactAccessRequestsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def create(
        self, conn: Connection, *, artifact_id: str, requester_user_id: str, message: str
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_access_requests (id, artifact_id, requester_user_id, message, status) "
                    "VALUES (:id, :aid, :uid, :msg, 'pending') ON CONFLICT DO NOTHING "
                    "RETURNING id, artifact_id, requester_user_id, message, status, created_at, "
                    "decided_at, decided_by, granted_level"
                ),
                {
                    "id": secrets.token_hex(16),
                    "aid": artifact_id,
                    "uid": requester_user_id,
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

    def get(self, request_id: str, *, conn: Connection | None = None) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_access_requests r WHERE r.id = :id",
            {"id": request_id},
            conn,
        )

    def pending_for(
        self, artifact_id: str, requester_user_id: str, *, conn: Connection | None = None
    ) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_access_requests r "
            "WHERE r.artifact_id = :aid AND r.requester_user_id = :uid AND r.status = 'pending'",
            {"aid": artifact_id, "uid": requester_user_id},
            conn,
        )

    def pending_in_scope(
        self, *, artifact_id: str | None = None, requester_user_id: str | None = None
    ) -> list[dict[str, Any]]:
        if artifact_id is None and requester_user_id is None:
            raise ValueError("pending_in_scope needs an artifact or a requester")
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_access_requests r WHERE r.status = 'pending' "
                        "AND (CAST(:aid AS text) IS NULL OR r.artifact_id = :aid) "
                        "AND (CAST(:uid AS text) IS NULL OR r.requester_user_id = :uid) "
                        "ORDER BY r.created_at, r.id"
                    ),
                    {"aid": artifact_id, "uid": requester_user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def with_open_notice(
        self,
        *,
        artifact_id: str | None = None,
        requester_user_id: str | None = None,
        limit: int = 500,
        after: tuple[Any, str] | None = None,
    ) -> list[dict[str, Any]]:
        after_created, after_id = after if after else (None, None)
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_access_requests r "
                        "JOIN notifications n ON n.event_key = 'access_request:' || r.id || CAST(:suffix AS text) "
                        "AND n.resolved_at IS NULL "
                        "WHERE (CAST(:aid AS text) IS NULL OR r.artifact_id = :aid) "
                        "AND (CAST(:uid AS text) IS NULL OR r.requester_user_id = :uid) "
                        "AND (CAST(:after_id AS text) IS NULL OR (r.created_at, r.id) > (:after_created, :after_id)) "
                        "GROUP BY r.id ORDER BY r.created_at, r.id LIMIT :limit"
                    ),
                    {
                        "aid": artifact_id,
                        "uid": requester_user_id,
                        "limit": limit,
                        "suffix": ":created",
                        "after_created": after_created,
                        "after_id": after_id,
                    },
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def latest_for(
        self,
        artifact_id: str,
        requester_user_id: str,
        *,
        status: str | None = None,
        conn: Connection | None = None,
    ) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM artifact_access_requests r "
            "WHERE r.artifact_id = :aid AND r.requester_user_id = :uid "
            "AND (CAST(:status AS text) IS NULL OR r.status = :status) "
            "ORDER BY r.created_at DESC, r.id DESC LIMIT 1",
            {"aid": artifact_id, "uid": requester_user_id, "status": status},
            conn,
        )

    def list(
        self,
        *,
        owner_user_id: str | None = None,
        artifact_id: str | None = None,
        status: str | None = "pending",
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS}, a.title AS artifact_title, a.owner_user_id AS artifact_owner_user_id, "
                        "a.status AS artifact_status, "
                        "u.name AS requester_name, u.email AS requester_email, u.active AS requester_active "
                        "FROM artifact_access_requests r "
                        "JOIN artifacts a ON a.id = r.artifact_id "
                        "JOIN users u ON u.id = r.requester_user_id "
                        "WHERE a.import_state IS NULL AND (CAST(:owner AS text) IS NULL OR a.owner_user_id = :owner) "
                        "AND (CAST(:aid AS text) IS NULL OR r.artifact_id = :aid) "
                        "AND (CAST(:status AS text) IS NULL OR r.status = :status) "
                        "ORDER BY r.created_at DESC, r.id DESC LIMIT :limit OFFSET :offset"
                    ),
                    {
                        "owner": owner_user_id,
                        "aid": artifact_id,
                        "status": status,
                        "limit": limit,
                        "offset": offset,
                    },
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def transition(
        self,
        conn: Connection,
        request_id: str,
        *,
        to: str,
        decided_by: str | None,
        granted_level: str | None = None,
    ) -> bool:
        if to not in _TERMINAL:
            raise ValueError(f"invalid target status: {to}")
        result = conn.execute(
            sa.text(
                "UPDATE artifact_access_requests SET status = :to, decided_at = now(), "
                "decided_by = :by, granted_level = :lvl WHERE id = :id AND status = 'pending'"
            ),
            {"to": to, "by": decided_by, "lvl": granted_level, "id": request_id},
        )
        return result.rowcount == 1

    @property
    def engine(self) -> Engine:
        return self._engine
