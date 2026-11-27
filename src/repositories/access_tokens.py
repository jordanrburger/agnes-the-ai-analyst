"""Repository for personal access tokens (#12)."""

import threading
from datetime import UTC, datetime
from collections.abc import Sequence
from typing import Any

import duckdb

_DEVICE_CAP_LOCK = threading.Lock()


class AccessTokenRepository:
    def __init__(self, conn: duckdb.DuckDBPyConnection):
        self.conn = conn

    def _row_to_dict(self, row) -> dict[str, Any] | None:
        if not row:
            return None
        columns = [desc[0] for desc in self.conn.description]
        return dict(zip(columns, row))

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
        if token_scopes:
            from src.repositories import RequiresPostgresBackend

            raise RequiresPostgresBackend("token_scopes")
        self.conn.execute(
            """INSERT INTO personal_access_tokens
            (id, user_id, name, token_hash, prefix, scopes, created_at, expires_at, agent_id, surface)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [id, user_id, name, token_hash, prefix, scopes, datetime.now(UTC), expires_at, agent_id, surface],
        )

    def get_by_id(self, token_id: str) -> dict[str, Any] | None:
        result = self.conn.execute("SELECT * FROM personal_access_tokens WHERE id = ?", [token_id]).fetchone()
        return self._row_to_dict(result)

    def list_for_user(self, user_id: str, include_revoked: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_access_tokens WHERE user_id = ?"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        rows = self.conn.execute(sql, [user_id]).fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def list_for_users(self, user_ids: Sequence[str], include_revoked: bool = True) -> list[dict[str, Any]]:
        if not user_ids:
            return []
        sql = "SELECT * FROM personal_access_tokens WHERE list_contains(?, user_id)"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        rows = self.conn.execute(sql, [list(user_ids)]).fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def list_all(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM personal_access_tokens ORDER BY created_at DESC").fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def list_all_with_user(
        self, limit: int = 1000, offset: int = 0, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Admin view: all tokens joined with the owning user's email.

        Returns dict rows including every column of `personal_access_tokens`
        plus a denormalized `user_email` key (may be NULL if the user row was
        deleted — the token itself survives until an admin revokes it).
        """
        rows = self.conn.execute(
            """
            SELECT t.*, u.email AS user_email
            FROM personal_access_tokens t
            LEFT JOIN users u ON u.id = t.user_id
            WHERE ? IS NULL OR t.user_id = ?
            ORDER BY t.created_at DESC, t.id DESC
            LIMIT ? OFFSET ?
            """,
            [user_id, user_id, limit, offset],
        ).fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def list_for_agent(self, agent_id: str, include_revoked: bool = True) -> list[dict[str, Any]]:
        sql = "SELECT * FROM personal_access_tokens WHERE agent_id = ?"
        if not include_revoked:
            sql += " AND revoked_at IS NULL"
        sql += " ORDER BY created_at DESC"
        rows = self.conn.execute(sql, [agent_id]).fetchall()
        if not rows:
            return []
        columns = [desc[0] for desc in self.conn.description]
        return [dict(zip(columns, r)) for r in rows]

    def revoke(self, token_id: str) -> bool:
        row = self.conn.execute(
            "UPDATE personal_access_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL RETURNING id",
            [datetime.now(UTC), token_id],
        ).fetchone()
        return row is not None

    def revoke_for_agent(self, agent_id: str) -> None:
        self.conn.execute(
            "UPDATE personal_access_tokens SET revoked_at = ? WHERE agent_id = ? AND revoked_at IS NULL",
            [datetime.now(UTC), agent_id],
        )

    def delete(self, token_id: str) -> None:
        self.conn.execute("DELETE FROM personal_access_tokens WHERE id = ?", [token_id])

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
        with _DEVICE_CAP_LOCK:
            self.conn.execute("BEGIN TRANSACTION")
            try:
                others = self.conn.execute(
                    """SELECT COUNT(*) FROM personal_access_tokens
                       WHERE user_id = ? AND scopes = ? AND revoked_at IS NULL AND name <> ?
                         AND (expires_at IS NULL OR expires_at > ?)""",
                    [user_id, scopes, name, datetime.now(UTC)],
                ).fetchone()
                if others is not None and others[0] >= cap:
                    self.conn.execute("ROLLBACK")
                    return None
                replaced = self.conn.execute(
                    """UPDATE personal_access_tokens SET revoked_at = ?
                       WHERE user_id = ? AND scopes = ? AND name = ? AND revoked_at IS NULL
                       RETURNING id""",
                    [datetime.now(UTC), user_id, scopes, name],
                ).fetchall()
                self.create(
                    id=id,
                    user_id=user_id,
                    name=name,
                    token_hash=token_hash,
                    prefix=prefix,
                    expires_at=expires_at,
                    scopes=scopes,
                    agent_id=agent_id,
                    surface=surface,
                )
            except Exception:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")
        return len(replaced)

    def mark_used(self, token_id: str, ip: str | None = None) -> None:
        self.conn.execute(
            "UPDATE personal_access_tokens SET last_used_at = ?, last_used_ip = ? WHERE id = ?",
            [datetime.now(UTC), ip, token_id],
        )

    def list_service_account_tokens_to_warn(self, now: datetime, until: datetime) -> list[dict[str, Any]]:
        from src.repositories import RequiresPostgresBackend

        raise RequiresPostgresBackend("service_accounts")

    def mark_expiry_warned(self, token_id: str, at: datetime | None = None) -> bool:
        from src.repositories import RequiresPostgresBackend

        raise RequiresPostgresBackend("service_accounts")
