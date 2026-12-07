from __future__ import annotations

import secrets
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_COLUMNS = (
    "t.id, t.app_id, t.from_user_id, t.to_user_id, t.message, t.status, "
    "t.owner_data_access_confirmed, t.keep_as_collaborator, t.close_reason, t.created_at, t.decided_at, t.decided_by"
)
_STATUSES = frozenset({"accepted", "declined", "cancelled", "closed"})


class DataAppOwnershipOffersPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @property
    def engine(self) -> Engine:
        return self._engine

    def create(
        self,
        conn: Connection,
        *,
        app_id: str,
        from_user_id: str,
        to_user_id: str,
        message: str,
        owner_data_access_confirmed: bool,
        keep_as_collaborator: bool,
    ) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    "INSERT INTO data_app_ownership_offers (id, app_id, from_user_id, to_user_id, message, status, "
                    "owner_data_access_confirmed, keep_as_collaborator) "
                    "VALUES (:id, :aid, :frm, :to, :msg, 'pending', :confirmed, :keep) "
                    "ON CONFLICT (app_id) WHERE status = 'pending' "
                    "DO NOTHING RETURNING id, app_id, from_user_id, to_user_id, message, status, "
                    "owner_data_access_confirmed, keep_as_collaborator, close_reason, "
                    "created_at, decided_at, decided_by"
                ),
                {
                    "id": secrets.token_hex(16),
                    "aid": app_id,
                    "frm": from_user_id,
                    "to": to_user_id,
                    "msg": message,
                    "confirmed": owner_data_access_confirmed,
                    "keep": keep_as_collaborator,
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
            f"SELECT {_COLUMNS} FROM data_app_ownership_offers t WHERE t.id = :id", {"id": transfer_id}, conn
        )

    def get_for_update(self, conn: Connection, transfer_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM data_app_ownership_offers t WHERE t.id = :id FOR UPDATE",
            {"id": transfer_id},
            conn,
        )

    def pending_for_app(self, conn: Connection | None, app_id: str) -> dict[str, Any] | None:
        return self._fetch_one(
            f"SELECT {_COLUMNS} FROM data_app_ownership_offers t WHERE t.app_id = :aid AND t.status = 'pending'",
            {"aid": app_id},
            conn,
        )

    def pending_ids_for_app(self, app_id: str) -> list[str]:
        with self._engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "SELECT id FROM data_app_ownership_offers "
                        "WHERE app_id = :aid AND status = 'pending' ORDER BY created_at, id"
                    ),
                    {"aid": app_id},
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
                    "UPDATE data_app_ownership_offers SET status = :to, decided_at = now(), "
                    "decided_by = :by, close_reason = :reason "
                    "WHERE id = :id AND status = :frm RETURNING 1"
                ),
                {"id": transfer_id, "to": to, "by": decided_by, "reason": close_reason, "frm": from_status},
            ).first()
            is not None
        )

    def settle_claim(self, offer_id: str, claim: str) -> bool:
        with self.engine.begin() as conn:
            return (
                conn.execute(
                    sa.text(
                        "UPDATE data_app_ownership_offers SET close_reason = NULL "
                        "WHERE id = :id AND status = 'accepted' AND close_reason = :claim RETURNING 1"
                    ),
                    {"id": offer_id, "claim": claim},
                ).first()
                is not None
            )

    def reopen_or_close(self, offer_id: str, decided_by: str, claim: str) -> bool:
        params = {"id": offer_id, "by": decided_by, "claim": claim}
        try:
            with self.engine.begin() as conn:
                return (
                    conn.execute(
                        sa.text(
                            "UPDATE data_app_ownership_offers SET status = 'pending', decided_at = NULL, "
                            "decided_by = NULL, close_reason = NULL "
                            "WHERE id = :id AND status = 'accepted' AND decided_by = :by AND close_reason = :claim "
                            "RETURNING 1"
                        ),
                        params,
                    ).first()
                    is not None
                )
        except sa.exc.IntegrityError:
            with self.engine.begin() as conn:
                self.transition(
                    conn,
                    offer_id,
                    to="closed",
                    decided_by=None,
                    close_reason="transfer_failed",
                    from_status="accepted",
                )
            return False

    def close_pending_for_app_in(
        self, conn: Connection, app_id: str, reason: str, *, except_id: str | None = None
    ) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE data_app_ownership_offers SET status = 'closed', decided_at = now(), "
                    "decided_by = NULL, close_reason = :reason "
                    "WHERE app_id = :aid AND status = 'pending' AND (CAST(:except AS text) IS NULL OR id <> :except) "
                    "RETURNING id"
                ),
                {"aid": app_id, "reason": reason, "except": except_id},
            ).scalars()
        )

    def count_created_since(self, conn: Connection, from_user_id: str, since: Any) -> int:
        return int(
            conn.execute(
                sa.text(
                    "SELECT count(*) FROM data_app_ownership_offers WHERE from_user_id = :frm AND created_at >= :since"
                ),
                {"frm": from_user_id, "since": since},
            ).scalar()
            or 0
        )

    def cancel_pending_between_in(self, conn: Connection, user_a: str, user_b: str, reason: str) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE data_app_ownership_offers SET status = 'cancelled', decided_at = now(), "
                    "decided_by = NULL, close_reason = :reason WHERE status = 'pending' AND "
                    "((from_user_id = :a AND to_user_id = :b) OR (from_user_id = :b AND to_user_id = :a)) RETURNING id"
                ),
                {"a": user_a, "b": user_b, "reason": reason},
            ).scalars()
        )

    def cancel_pending_for_user_in(self, conn: Connection, user_id: str, reason: str) -> list[str]:
        return list(
            conn.execute(
                sa.text(
                    "UPDATE data_app_ownership_offers SET status = 'cancelled', decided_at = now(), "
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
                        f"SELECT {_COLUMNS} FROM data_app_ownership_offers t WHERE t.status = 'pending' "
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
