from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class ArtifactMediaConversionsPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def store(
        self,
        conn: Connection,
        artifact_id: str,
        page_id: str,
        publish_token: str,
        revision: int | None,
        *,
        converted: int,
        uploaded: int,
        skipped: dict[str, int],
        inline_bytes_removed: int,
    ) -> None:
        conn.execute(
            sa.text(
                "INSERT INTO artifact_media_conversions (artifact_id, page_id, publish_token, revision, converted, "
                "uploaded, skipped, inline_bytes_removed) VALUES (:artifact, :page, :token, :revision, :converted, "
                ":uploaded, CAST(:skipped AS jsonb), :removed) ON CONFLICT DO NOTHING"
            ),
            {
                "artifact": artifact_id,
                "page": page_id,
                "token": publish_token,
                "revision": revision,
                "converted": converted,
                "uploaded": uploaded,
                "skipped": json.dumps(skipped, sort_keys=True),
                "removed": inline_bytes_removed,
            },
        )

    def get(self, page_id: str, publish_token: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT artifact_id, page_id, publish_token, revision, converted, uploaded, skipped, "
                        "inline_bytes_removed FROM artifact_media_conversions "
                        "WHERE page_id = :page AND publish_token = :token"
                    ),
                    {"page": page_id, "token": publish_token},
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None
