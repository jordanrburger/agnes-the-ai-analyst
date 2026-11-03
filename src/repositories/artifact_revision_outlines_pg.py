from __future__ import annotations

import json
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine


class ArtifactRevisionOutlinesPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def get(self, page_id: str, revision: int, *, conn: Connection | None = None) -> dict[str, Any] | None:
        statement = sa.text(
            "SELECT artifact_id, page_id, revision, status, source_sha256, parser_version, section_count, sections "
            "FROM artifact_revision_outlines WHERE page_id = :page AND revision = :revision"
        )
        params = {"page": page_id, "revision": revision}
        if conn is not None:
            row = conn.execute(statement, params).mappings().first()
        else:
            with self.engine.connect() as own:
                row = own.execute(statement, params).mappings().first()
        return dict(row) if row else None

    @staticmethod
    def _revision_exists(conn: Connection, artifact_id: str, page_id: str, revision: int) -> bool:
        locked = conn.execute(
            sa.text("SELECT 1 FROM artifacts WHERE id = :artifact FOR UPDATE"), {"artifact": artifact_id}
        ).first()
        if locked is None:
            return False
        return bool(
            conn.execute(
                sa.text(
                    "SELECT CASE WHEN :page = 'ap_' || md5('home:' || :artifact) THEN EXISTS ("
                    "SELECT 1 FROM artifact_versions WHERE artifact_id = :artifact AND number = :revision "
                    "AND state = 'live') "
                    "ELSE EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :page AND number = :revision "
                    "AND state = 'live') END"
                ),
                {"artifact": artifact_id, "page": page_id, "revision": revision},
            ).scalar()
        )

    def store(
        self,
        conn: Connection,
        artifact_id: str,
        page_id: str,
        revision: int,
        *,
        status: str,
        source_sha256: str | None,
        parser_version: int,
        section_count: int,
        sections: list[dict],
        replace_stale: bool = False,
    ) -> bool:
        if not self._revision_exists(conn, artifact_id, page_id, revision):
            return False
        conflict = (
            "DO UPDATE SET status = EXCLUDED.status, source_sha256 = EXCLUDED.source_sha256, "
            "parser_version = EXCLUDED.parser_version, section_count = EXCLUDED.section_count, "
            "sections = EXCLUDED.sections, created_at = now() "
            "WHERE o.parser_version <> EXCLUDED.parser_version OR o.status = 'too_many'"
            if replace_stale
            else "DO NOTHING"
        )
        return bool(
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_revision_outlines AS o "
                    "(artifact_id, page_id, revision, status, source_sha256, parser_version, section_count, sections) "
                    "VALUES (:artifact, :page, :revision, :status, :sha, :parser, :count, CAST(:sections AS jsonb)) "
                    f"ON CONFLICT (page_id, revision) {conflict}"
                ),
                {
                    "artifact": artifact_id,
                    "page": page_id,
                    "revision": revision,
                    "status": status,
                    "sha": source_sha256,
                    "parser": parser_version,
                    "count": section_count,
                    "sections": json.dumps(sections),
                },
            ).rowcount
        )

    def delete_home(self, conn: Connection, artifact_id: str, revision: int) -> None:
        conn.execute(
            sa.text(
                "DELETE FROM artifact_revision_outlines "
                "WHERE artifact_id = :artifact AND page_id = 'ap_' || md5('home:' || :artifact) "
                "AND revision = :revision"
            ),
            {"artifact": artifact_id, "revision": revision},
        )
