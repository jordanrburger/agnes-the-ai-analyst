from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from app.secrets_vault import decrypt_optional, encrypt_secret

FLOW_TTL_SECONDS = 600


class SourceOAuthFlowsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def create(self, nonce: str, user_id: str, connection_key: str, code_verifier: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "DELETE FROM source_oauth_flows WHERE created_at < CURRENT_TIMESTAMP - make_interval(secs => :ttl)"
                ),
                {"ttl": FLOW_TTL_SECONDS},
            )
            conn.execute(
                sa.text(
                    """INSERT INTO source_oauth_flows (nonce, user_id, connection_key, code_verifier_enc)
                       VALUES (:nonce, :user_id, :connection_key, :verifier_enc)"""
                ),
                {
                    "nonce": nonce,
                    "user_id": user_id,
                    "connection_key": connection_key,
                    "verifier_enc": encrypt_secret(code_verifier),
                },
            )

    def consume(self, nonce: str, *, now: datetime | None = None) -> dict[str, Any] | None:
        with self._engine.begin() as conn:
            row = (
                conn.execute(
                    sa.text(
                        """DELETE FROM source_oauth_flows WHERE nonce = :nonce
                           RETURNING user_id, connection_key, code_verifier_enc, created_at,
                                     (created_at >= COALESCE(CAST(:now AS timestamptz), CURRENT_TIMESTAMP)
                                                     - make_interval(secs => :ttl)) AS fresh"""
                    ),
                    {"nonce": nonce, "now": now, "ttl": FLOW_TTL_SECONDS},
                )
                .mappings()
                .first()
            )
        if row is None or not row["fresh"]:
            return None
        verifier = decrypt_optional(row["code_verifier_enc"], context=f"source_oauth_flows.code_verifier[{nonce[:8]}]")
        if verifier is None:
            return None
        return {
            "user_id": row["user_id"],
            "connection_key": row["connection_key"],
            "code_verifier": verifier,
            "created_at": row["created_at"],
        }
