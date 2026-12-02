from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class ReceiptConflict(Exception):
    def __init__(self, existing: dict[str, Any] | None) -> None:
        super().__init__("text edit receipt conflict")
        self.existing = existing


_COLUMNS = (
    "artifact_id, publish_token, key_sha256, request_sha256, revision, replacements, companion, details, created_at"
)


class ArtifactTextEditsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def store(
        self,
        conn: Connection,
        artifact_id: str,
        publish_token: str,
        *,
        key_sha256: str,
        request_sha256: str,
        revision: int,
        replacements: int,
        companion: str,
        details: dict[str, Any],
    ) -> None:
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_text_edits (artifact_id, publish_token, key_sha256, request_sha256, revision, "
                "replacements, companion, details) VALUES (:artifact, :token, :key, :digest, :revision, "
                ":replacements, :companion, CAST(:details AS jsonb)) ON CONFLICT DO NOTHING RETURNING publish_token"
            ),
            {
                "artifact": artifact_id,
                "token": publish_token,
                "key": key_sha256,
                "digest": request_sha256,
                "revision": revision,
                "replacements": replacements,
                "companion": companion,
                "details": json.dumps(details, sort_keys=True),
            },
        ).first()
        if inserted is None:
            raise ReceiptConflict(self._by_key(conn, artifact_id, key_sha256))

    @staticmethod
    def _by_key(conn: Connection, artifact_id: str, key_sha256: str) -> dict[str, Any] | None:
        row = (
            conn.execute(
                sa.text(
                    f"SELECT {_COLUMNS} FROM artifact_text_edits WHERE artifact_id = :artifact AND key_sha256 = :key"
                ),
                {"artifact": artifact_id, "key": key_sha256},
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None

    def get_by_key(self, artifact_id: str, key_sha256: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            return self._by_key(conn, artifact_id, key_sha256)

    def get(self, artifact_id: str, publish_token: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        f"SELECT {_COLUMNS} FROM artifact_text_edits "
                        "WHERE artifact_id = :artifact AND publish_token = :token"
                    ),
                    {"artifact": artifact_id, "token": publish_token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None
