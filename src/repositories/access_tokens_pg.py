"""Postgres-backed personal_access_tokens repository.

Mirrors ``src/repositories/access_tokens.py``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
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
        token_scopes: list[str] | None = None,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO personal_access_tokens
                       (id, user_id, name, token_hash, prefix, scopes, created_at, expires_at, agent_id, surface,
                        token_scopes)
                       VALUES (:id, :user_id, :name, :token_hash, :prefix, :scopes, :now, :expires_at, :agent_id, :surface,
                               CAST(:token_scopes AS JSONB))"""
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
                    "token_scopes": json.dumps(list(token_scopes)) if token_scopes else None,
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
        return self.list_for_users([user_id], include_revoked)

    def list_for_users(self, user_ids: Sequence[str], include_revoked: bool = True) -> list[dict[str, Any]]:
        if not user_ids:
            return []
        sql = "SELECT * FROM personal_access_tokens WHERE user_id = ANY(CAST(:uids AS text[]))"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        with self._engine.connect() as conn:
            rows = conn.execute(sa.text(sql), {"uids": list(user_ids)}).mappings().all()
        return [dict(r) for r in rows]

    def list_all(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(sa.text("SELECT * FROM personal_access_tokens ORDER BY created_at DESC")).mappings().all()
            )
        return [dict(r) for r in rows]

    def list_all_with_user(
        self, limit: int = 1000, offset: int = 0, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT t.*, u.email AS user_email
                       FROM personal_access_tokens t
                       LEFT JOIN users u ON u.id = t.user_id
                       WHERE CAST(:user_id AS TEXT) IS NULL OR t.user_id = :user_id
                       ORDER BY t.created_at DESC, t.id DESC
                       LIMIT :limit OFFSET :offset"""
                    ),
                    {"limit": limit, "offset": offset, "user_id": user_id},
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

    def revoke(self, token_id: str) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("UPDATE personal_access_tokens SET revoked_at = :now WHERE id = :id AND revoked_at IS NULL"),
                {"now": datetime.now(UTC), "id": token_id},
            )
        return bool(result.rowcount)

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

    def create_replacing_device_token(
        self,
        id: str,
        user_id: str,
        name: str,
        token_hash: str,
        prefix: str,
        expires_at: datetime | None = None,
        scopes: str | None = None,
        *,
        cap: int,
        agent_id: str | None = None,
        surface: str = "all",
    ) -> int | None:
        now = datetime.now(UTC)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('personal_access_tokens:' || CAST(:uid AS TEXT)))"),
                {"uid": user_id},
            )
            others = conn.execute(
                sa.text(
                    """SELECT COUNT(*) FROM personal_access_tokens
                       WHERE user_id = :uid AND scopes = :scopes AND revoked_at IS NULL AND name <> :name
                         AND (expires_at IS NULL OR expires_at > :now)"""
                ),
                {"uid": user_id, "scopes": scopes, "name": name, "now": now},
            ).scalar_one()
            if others >= cap:
                return None
            replaced = conn.execute(
                sa.text(
                    """UPDATE personal_access_tokens SET revoked_at = :now
                       WHERE user_id = :uid AND scopes = :scopes AND name = :name AND revoked_at IS NULL
                       RETURNING id"""
                ),
                {"now": now, "uid": user_id, "scopes": scopes, "name": name},
            ).fetchall()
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
                    "now": now,
                    "expires_at": expires_at,
                    "agent_id": agent_id,
                    "surface": surface,
                },
            )
        return len(replaced)

    def mark_used(self, token_id: str, ip: str | None = None) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("UPDATE personal_access_tokens SET last_used_at = :now, last_used_ip = :ip WHERE id = :id"),
                {"now": datetime.now(UTC), "ip": ip, "id": token_id},
            )

    def mark_repeat_use(self, token_id: str, ip: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """UPDATE personal_access_tokens SET last_used_at = :now
                       WHERE id = (
                           SELECT id FROM personal_access_tokens
                           WHERE id = :id AND last_used_ip = :ip AND last_used_at < :now
                           FOR NO KEY UPDATE SKIP LOCKED
                       )"""
                ),
                {"now": datetime.now(UTC), "ip": ip, "id": token_id},
            )

    def list_service_account_tokens_to_warn(self, now: datetime, until: datetime) -> list[dict[str, Any]]:
        from src.service_accounts import SERVICE_ACCOUNT_KIND

        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        """SELECT t.id, t.name, t.scopes, t.token_scopes, t.expires_at, t.last_used_at,
                                  t.last_used_ip, u.id AS user_id, u.email AS user_email, u.name AS user_name
                             FROM personal_access_tokens t
                             JOIN users u ON u.id = t.user_id
                            WHERE u.kind = :kind AND u.active
                              AND t.revoked_at IS NULL AND t.expiry_warned_at IS NULL
                              AND t.expires_at > :now AND t.expires_at <= :until
                            ORDER BY t.expires_at, t.id"""
                    ),
                    {"kind": SERVICE_ACCOUNT_KIND, "now": now, "until": until},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def mark_expiry_warned(self, token_id: str, at: datetime | None = None) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    "UPDATE personal_access_tokens SET expiry_warned_at = :at WHERE id = :id AND expiry_warned_at IS NULL"
                ),
                {"at": at or datetime.now(UTC), "id": token_id},
            )
        return bool(result.rowcount)
