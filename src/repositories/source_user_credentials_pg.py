from __future__ import annotations

import hmac
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from app.secrets_vault import decrypt_optional, encrypt_secret

_LIST_COLUMNS = (
    "connection_key, user_id, expires_at, scopes, subject, display_key, status, generation, created_at, updated_at"
)


class SourceUserCredentialsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def upsert(
        self,
        connection_key: str,
        user_id: str,
        *,
        access_token: str,
        refresh_token: str | None,
        expires_at: datetime | None,
        scopes: str | None,
        subject: str,
        display_key: str,
    ) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    """INSERT INTO source_user_credentials
                           (connection_key, user_id, access_token_enc, refresh_token_enc,
                            expires_at, scopes, subject, display_key)
                       VALUES (:connection_key, :user_id, :access_enc, :refresh_enc,
                               :expires_at, :scopes, :subject, :display_key)
                       ON CONFLICT (connection_key, user_id) DO UPDATE SET
                           access_token_enc  = EXCLUDED.access_token_enc,
                           refresh_token_enc = EXCLUDED.refresh_token_enc,
                           expires_at        = EXCLUDED.expires_at,
                           scopes            = EXCLUDED.scopes,
                           subject           = EXCLUDED.subject,
                           display_key       = EXCLUDED.display_key,
                           status            = 'active',
                           generation        = nextval('source_user_credentials_generation_seq'),
                           updated_at        = CURRENT_TIMESTAMP"""
                ),
                {
                    "connection_key": connection_key,
                    "user_id": user_id,
                    "access_enc": encrypt_secret(access_token),
                    "refresh_enc": encrypt_secret(refresh_token) if refresh_token else None,
                    "expires_at": expires_at,
                    "scopes": scopes,
                    "subject": subject,
                    "display_key": display_key,
                },
            )

    def get(self, connection_key: str, user_id: str) -> dict[str, Any] | None:
        with self._engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text("SELECT * FROM source_user_credentials WHERE connection_key = :k AND user_id = :u"),
                    {"k": connection_key, "u": user_id},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        d = dict(row)
        access_enc = d.pop("access_token_enc", None)
        refresh_enc = d.pop("refresh_token_enc", None)
        access_token = decrypt_optional(
            access_enc, context=f"source_user_credentials.access_token[{connection_key}/{user_id}]"
        )
        if access_token is None:
            return None
        d["access_token"] = access_token
        d["refresh_token"] = decrypt_optional(
            refresh_enc, context=f"source_user_credentials.refresh_token[{connection_key}/{user_id}]"
        )
        return d

    def update_tokens(
        self,
        connection_key: str,
        user_id: str,
        *,
        access_token: str,
        expires_at: datetime | None,
        expected_generation: int,
        refresh_token: str | None = None,
    ) -> bool:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text(
                    """UPDATE source_user_credentials SET
                           access_token_enc  = :access_enc,
                           refresh_token_enc = COALESCE(:refresh_enc, refresh_token_enc),
                           expires_at        = :expires_at,
                           updated_at        = CURRENT_TIMESTAMP
                       WHERE connection_key = :k AND user_id = :u
                         AND status = 'active' AND generation = :g"""
                ),
                {
                    "access_enc": encrypt_secret(access_token),
                    "refresh_enc": encrypt_secret(refresh_token) if refresh_token else None,
                    "expires_at": expires_at,
                    "k": connection_key,
                    "u": user_id,
                    "g": expected_generation,
                },
            )
            return (result.rowcount or 0) > 0

    def mark_expired(self, connection_key: str, user_id: str, *, expected_generation: int | None = None) -> bool:
        sql = """UPDATE source_user_credentials
                 SET status = 'expired', updated_at = CURRENT_TIMESTAMP
                 WHERE connection_key = :k AND user_id = :u"""
        params: dict[str, Any] = {"k": connection_key, "u": user_id}
        if expected_generation is not None:
            sql += " AND generation = :g"
            params["g"] = expected_generation
        with self._engine.begin() as conn:
            result = conn.execute(sa.text(sql), params)
            return (result.rowcount or 0) > 0

    def invalidate_access_token(
        self, connection_key: str, user_id: str, *, expected_generation: int, rejected_token: str
    ) -> bool:
        params = {"k": connection_key, "u": user_id, "g": expected_generation}
        with self._engine.begin() as conn:
            stored = conn.execute(
                sa.text(
                    """SELECT access_token_enc FROM source_user_credentials
                       WHERE connection_key = :k AND user_id = :u
                         AND status = 'active' AND generation = :g
                       FOR UPDATE"""
                ),
                params,
            ).first()
            if stored is None:
                return False
            current = decrypt_optional(
                stored[0], context=f"source_user_credentials.access_token[{connection_key}/{user_id}]"
            )
            if current is None or not hmac.compare_digest(current.encode(), rejected_token.encode()):
                return False
            result = conn.execute(
                sa.text(
                    """UPDATE source_user_credentials
                       SET expires_at = CURRENT_TIMESTAMP, updated_at = CURRENT_TIMESTAMP
                       WHERE connection_key = :k AND user_id = :u
                         AND status = 'active' AND generation = :g"""
                ),
                params,
            )
            return (result.rowcount or 0) > 0

    def delete(self, connection_key: str, user_id: str) -> int:
        with self._engine.begin() as conn:
            result = conn.execute(
                sa.text("DELETE FROM source_user_credentials WHERE connection_key = :k AND user_id = :u"),
                {"k": connection_key, "u": user_id},
            )
            return result.rowcount or 0

    def list_for_user(self, user_id: str) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        f"SELECT {_LIST_COLUMNS} FROM source_user_credentials "
                        "WHERE user_id = :u ORDER BY connection_key"
                    ),
                    {"u": user_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_connected_user_ids(self, connection_key: str) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT user_id FROM source_user_credentials "
                    "WHERE connection_key = :k AND status = 'active' ORDER BY user_id"
                ),
                {"k": connection_key},
            ).fetchall()
        return [r[0] for r in rows]
