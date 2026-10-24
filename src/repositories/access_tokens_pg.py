"""Postgres-backed personal_access_tokens repository.

Mirrors ``src/repositories/access_tokens.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine


class AccessTokenPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def create(
        self,
        id: str,
        user_id: str,
        name: str,
        token_hash: str,
        prefix: str,
        expires_at: datetime | None = None,
        scopes: str | None = None,
        *,
        agent_id: str | None = None,
        surface: str = "all",
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO personal_access_tokens
                       (id, user_id, name, token_hash, prefix, scopes, created_at, expires_at, agent_id, surface)
                       VALUES (:id, :user_id, :name, :token_hash, :prefix, :scopes, :now, :expires_at, :agent_id, :surface)"""
                ),
                {
                    "id": id,
                    "user_id": user_id,
                    "name": name,
                    "token_hash": token_hash,
                    "prefix": prefix,
                    "scopes": scopes,
                    "now": datetime.now(UTC),
                    "expires_at": expires_at,
                    "agent_id": agent_id,
                    "surface": surface,
                },
            )

    def get_by_id(self, token_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM personal_access_tokens WHERE id = :id"),
                    {"id": token_id},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    def list_for_user(self, user_id: str, include_revoked: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_access_tokens WHERE user_id = :uid"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"uid": user_id}).mappings().all()
        return [dict(r) for r in rows]

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text("SELECT * FROM personal_access_tokens ORDER BY created_at DESC")).mappings().all()
            )
        return [dict(r) for r in rows]

    def list_all_with_user(self, limit: int = 1000, offset: int = 0) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT t.*, u.email AS user_email
                       FROM personal_access_tokens t
                       LEFT JOIN users u ON u.id = t.user_id
                       ORDER BY t.created_at DESC
                       LIMIT :limit OFFSET :offset"""
                    ),
                    {"limit": limit, "offset": offset},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_for_agent(self, agent_id: str, include_revoked: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_access_tokens WHERE agent_id = :agent_id"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"agent_id": agent_id}).mappings().all()
        return [dict(r) for r in rows]

    def revoke(self, token_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE personal_access_tokens SET revoked_at = :now WHERE id = :id"),
                {"now": datetime.now(UTC), "id": token_id},
            )

    def revoke_for_agent(self, agent_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "UPDATE personal_access_tokens SET revoked_at = :now "
                    "WHERE agent_id = :agent_id AND revoked_at IS NULL"
                ),
                {"now": datetime.now(UTC), "agent_id": agent_id},
            )

    def delete(self, token_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("DELETE FROM personal_access_tokens WHERE id = :id"),
                {"id": token_id},
            )

    def settle_device_token(
        self,
        token_id: str,
        user_id: str,
        name: str,
        scopes: str,
        cap: int,
    ) -> tuple[bool, int]:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_access_tokens:' || CAST(:uid AS TEXT)))"),
                {"uid": user_id},
            )
            others = conn.execute(
                sa.text(
                    """SELECT COUNT(*) FROM personal_access_tokens
                       WHERE user_id = :uid AND scopes = :scopes AND revoked_at IS NULL AND name <> :name"""
                ),
                {"uid": user_id, "scopes": scopes, "name": name},
            ).scalar_one()
            if others >= cap:
                conn.execute(sa.text("DELETE FROM personal_access_tokens WHERE id = :id"), {"id": token_id})
                return False, 0
            replaced = conn.execute(
                sa.text(
                    """UPDATE personal_access_tokens SET revoked_at = :now
                       WHERE user_id = :uid AND scopes = :scopes AND name = :name
                         AND revoked_at IS NULL
                         AND (created_at < (SELECT created_at FROM personal_access_tokens WHERE id = :id)
                              OR (created_at = (SELECT created_at FROM personal_access_tokens WHERE id = :id)
                                  AND id < :id))
                       RETURNING id"""
                ),
                {"now": datetime.now(UTC), "uid": user_id, "scopes": scopes, "name": name, "id": token_id},
            ).fetchall()
        return True, len(replaced)

    def mark_used(self, token_id: str, ip: str | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE personal_access_tokens SET last_used_at = :now, last_used_ip = :ip WHERE id = :id"),
                {"now": datetime.now(UTC), "ip": ip, "id": token_id},
            )
