from __future__ import annotations

import builtins
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine

_DISPLAYED = (
    "((p.kind = 'home' AND a.head_version = l.revision) "
    "OR (p.kind = 'page' AND p.head_version = l.revision AND p.trashed_at IS NULL))"
)


class ArtifactRevisionLinksPgRepository:
    def __init__(self, engine: Engine):
        self.engine = engine

    def record(
        self,
        conn: Connection,
        artifact_id: str,
        page_id: str,
        revision: int,
        targets: builtins.list[str],
        *,
        truncated: bool = False,
        unreadable: bool = False,
    ) -> bool:
        locked = conn.execute(
            sa.text("SELECT 1 FROM artifacts WHERE id = :artifact FOR UPDATE"), {"artifact": artifact_id}
        ).first()
        if locked is None:
            return False
        exists = conn.execute(
            sa.text(
                "SELECT CASE WHEN :page = 'ap_' || md5('home:' || :artifact) THEN EXISTS ("
                "SELECT 1 FROM artifact_versions WHERE artifact_id = :artifact AND number = :revision) "
                "ELSE EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :page AND number = :revision) END"
            ),
            {"artifact": artifact_id, "page": page_id, "revision": revision},
        ).scalar()
        if not exists:
            return False
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_link_scans (artifact_id, page_id, revision, truncated, unreadable) "
                "VALUES (:artifact, :page, :revision, :truncated, :unreadable) ON CONFLICT DO NOTHING"
            ),
            {
                "artifact": artifact_id,
                "page": page_id,
                "revision": revision,
                "truncated": truncated,
                "unreadable": unreadable,
            },
        ).rowcount
        if not inserted:
            return False
        if targets:
            conn.execute(
                sa.text(
                    "INSERT INTO artifact_revision_links (artifact_id, page_id, revision, ordinal, target_ref) "
                    "SELECT :artifact, :page, :revision, t.ordinality - 1, t.ref "
                    "FROM unnest(CAST(:refs AS text[])) WITH ORDINALITY AS t(ref, ordinality)"
                ),
                {"artifact": artifact_id, "page": page_id, "revision": revision, "refs": targets},
            )
        return True

    def outgoing(self, artifact_id: str, page_id: str, revision: int) -> tuple[bool, bool, builtins.list[str]]:
        with self.engine.connect() as conn:
            scan = (
                conn.execute(
                    sa.text(
                        "SELECT truncated FROM artifact_revision_link_scans "
                        "WHERE artifact_id = :artifact AND page_id = :page AND revision = :revision"
                    ),
                    {"artifact": artifact_id, "page": page_id, "revision": revision},
                )
                .mappings()
                .first()
            )
            if scan is None:
                return False, False, []
            refs = conn.execute(
                sa.text(
                    "SELECT target_ref FROM artifact_revision_links "
                    "WHERE page_id = :page AND revision = :revision ORDER BY ordinal"
                ),
                {"page": page_id, "revision": revision},
            ).scalars()
            return True, bool(scan["truncated"]), [str(ref) for ref in refs]

    def displayed_gaps(self, artifact_id: str) -> tuple[int, int]:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT "
                        "count(*) FILTER (WHERE s.page_id IS NULL) AS unscanned, "
                        "count(*) FILTER (WHERE s.truncated) AS truncated "
                        "FROM ("
                        "  SELECT a.home_page_id AS page_id, a.head_version AS revision FROM artifacts a "
                        "  WHERE a.id = :artifact AND a.head_version IS NOT NULL "
                        "  UNION ALL "
                        "  SELECT p.id, p.head_version FROM artifact_pages p "
                        "  WHERE p.artifact_id = :artifact AND p.kind = 'page' AND p.head_version IS NOT NULL "
                        "  AND p.trashed_at IS NULL"
                        ") d LEFT JOIN artifact_revision_link_scans s ON s.page_id = d.page_id AND s.revision = d.revision"
                    ),
                    {"artifact": artifact_id},
                )
                .mappings()
                .one()
            )
        return int(row["unscanned"]), int(row["truncated"])

    def aliases_of(self, artifact_id: str, page_id: str) -> builtins.list[str]:
        with self.engine.connect() as conn:
            return [
                str(alias)
                for alias in conn.execute(
                    sa.text(
                        "SELECT alias FROM artifact_page_aliases WHERE artifact_id = :artifact AND page_id = :page"
                    ),
                    {"artifact": artifact_id, "page": page_id},
                ).scalars()
            ]

    def backlinks(
        self, artifact_id: str, refs: builtins.list[str], *, exclude_page_id: str
    ) -> builtins.list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT DISTINCT l.page_id, l.revision, p.kind, p.title, p.position, p.created_at, "
                    "a.title AS artifact_title "
                    "FROM artifact_revision_links l "
                    "JOIN artifact_pages p ON p.artifact_id = l.artifact_id AND p.id = l.page_id "
                    "JOIN artifacts a ON a.id = l.artifact_id "
                    "WHERE l.artifact_id = :artifact AND l.target_ref = ANY(:refs) AND l.page_id <> :self "
                    f"AND {_DISPLAYED} "
                    "ORDER BY p.kind, p.position, p.created_at, l.page_id"
                ),
                {"artifact": artifact_id, "refs": refs, "self": exclude_page_id},
            ).mappings()
            return [dict(row) for row in rows]

    def backlink_counts(self, artifact_id: str) -> dict[str, int]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT t.target AS target, count(DISTINCT l.page_id) AS sources "
                    "FROM artifact_revision_links l "
                    "JOIN artifact_pages p ON p.artifact_id = l.artifact_id AND p.id = l.page_id "
                    "JOIN artifacts a ON a.id = l.artifact_id "
                    "LEFT JOIN artifact_page_aliases al ON al.artifact_id = l.artifact_id AND al.alias = l.target_ref "
                    "CROSS JOIN LATERAL (SELECT CASE WHEN l.target_ref = 'home' THEN a.home_page_id "
                    "ELSE coalesce(al.page_id, l.target_ref) END AS target) t "
                    "WHERE l.artifact_id = :artifact AND l.page_id <> t.target AND "
                    f"{_DISPLAYED} "
                    "GROUP BY t.target"
                ),
                {"artifact": artifact_id},
            ).mappings()
            return {str(row["target"]): int(row["sources"]) for row in rows}

    def resolve(self, artifact_id: str, refs: builtins.list[str]) -> dict[str, dict[str, Any]]:
        if not refs:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT r.ref AS ref, p.id, p.kind, p.title, p.trashed_at, p.head_version "
                    "FROM unnest(CAST(:refs AS text[])) AS r(ref) "
                    "JOIN artifacts a ON a.id = :artifact "
                    "JOIN artifact_pages p ON p.artifact_id = a.id AND p.id = CASE WHEN r.ref = 'home' "
                    "THEN a.home_page_id ELSE coalesce((SELECT al.page_id FROM artifact_page_aliases al "
                    "WHERE al.artifact_id = a.id AND al.alias = r.ref), r.ref) END"
                ),
                {"refs": refs, "artifact": artifact_id},
            ).mappings()
            return {str(row["ref"]): dict(row) for row in rows}

    def unscanned(self, limit: int, *, skip: builtins.set[tuple[str, int]]) -> builtins.list[dict[str, Any]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT * FROM ("
                    "  SELECT a.id AS artifact_id, a.home_page_id AS page_id, v.number AS revision, "
                    "  v.source_key AS source_key, (a.head_version = v.number) AS displayed "
                    "  FROM artifact_versions v JOIN artifacts a ON a.id = v.artifact_id "
                    "  WHERE v.state = 'live' AND a.import_state IS NULL AND NOT EXISTS ("
                    "    SELECT 1 FROM artifact_revision_link_scans s "
                    "    WHERE s.page_id = a.home_page_id AND s.revision = v.number) "
                    "  UNION ALL "
                    "  SELECT p.artifact_id, p.id, pv.number, pv.source_key, (p.head_version = pv.number) "
                    "  FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                    "  WHERE pv.state = 'live' AND p.kind = 'page' AND NOT EXISTS ("
                    "    SELECT 1 FROM artifact_revision_link_scans s "
                    "    WHERE s.page_id = pv.page_id AND s.revision = pv.number)"
                    ") u ORDER BY displayed DESC, artifact_id, page_id, revision LIMIT :limit"
                ),
                {"limit": limit + len(skip)},
            ).mappings()
            found = [dict(row) for row in rows if (row["page_id"], int(row["revision"])) not in skip]
        return found[:limit]
