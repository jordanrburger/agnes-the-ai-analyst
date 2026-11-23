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

    def get_many(self, keys: list[tuple[str, int]]) -> dict[tuple[str, int], dict[str, Any]]:
        if not keys:
            return {}
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT o.page_id, o.revision, o.status, o.parser_version, o.section_count, o.sections "
                        "FROM artifact_revision_outlines o "
                        "JOIN unnest(CAST(:pages AS varchar[]), CAST(:revisions AS int[])) AS k(page_id, revision) "
                        "ON k.page_id = o.page_id AND k.revision = o.revision"
                    ),
                    {"pages": [k[0] for k in keys], "revisions": [int(k[1]) for k in keys]},
                )
                .mappings()
                .all()
            )
        out: dict[tuple[str, int], dict[str, Any]] = {}
        for row in rows:
            item = dict(row)
            if isinstance(item["sections"], str):
                item["sections"] = json.loads(item["sections"])
            out[(item["page_id"], int(item["revision"]))] = item
        return out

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
