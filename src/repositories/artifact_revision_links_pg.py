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

    def _locked_revision(self, conn: Connection, artifact_id: str, page_id: str, revision: int) -> bool:
        locked = conn.execute(
            sa.text("SELECT 1 FROM artifacts WHERE id = :artifact FOR UPDATE"), {"artifact": artifact_id}
        ).first()
        if locked is None:
            return False
        return bool(
            conn.execute(
                sa.text(
                    "SELECT CASE WHEN :page = 'ap_' || md5('home:' || :artifact) THEN EXISTS ("
                    "SELECT 1 FROM artifact_versions WHERE artifact_id = :artifact AND number = :revision) "
                    "ELSE EXISTS (SELECT 1 FROM artifact_page_versions WHERE page_id = :page AND number = :revision) END"
                ),
                {"artifact": artifact_id, "page": page_id, "revision": revision},
            ).scalar()
        )

    def record(
        self,
        conn: Connection,
        artifact_id: str,
        page_id: str,
        revision: int,
        targets: builtins.list[str],
        *,
        truncation: str | None = None,
        unreadable: bool = False,
    ) -> bool:
        if not self._locked_revision(conn, artifact_id, page_id, revision):
            return False
        inserted = conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_link_scans AS s "
                "(artifact_id, page_id, revision, truncation, unreadable, done, attempts) "
                "VALUES (:artifact, :page, :revision, :truncation, :unreadable, true, 0) "
                "ON CONFLICT (page_id, revision) DO UPDATE SET truncation = EXCLUDED.truncation, "
                "unreadable = EXCLUDED.unreadable, done = true, retry_at = NULL, scanned_at = now() "
                "WHERE s.done = false"
            ),
            {
                "artifact": artifact_id,
                "page": page_id,
                "revision": revision,
                "truncation": truncation,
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

    def fail(
        self,
        conn: Connection,
        artifact_id: str,
        page_id: str,
        revision: int,
        *,
        max_attempts: int,
        backoff_seconds: int,
    ) -> bool | None:
        if not self._locked_revision(conn, artifact_id, page_id, revision):
            return None
        row = conn.execute(
            sa.text(
                "INSERT INTO artifact_revision_link_scans AS s "
                "(artifact_id, page_id, revision, unreadable, done, attempts, retry_at) "
                "VALUES (:artifact, :page, :revision, :final1, :final1, 1, now() + make_interval(secs => CAST(:backoff AS double precision))) "
                "ON CONFLICT (page_id, revision) DO UPDATE SET attempts = s.attempts + 1, "
                "unreadable = (s.attempts + 1 >= :max), done = (s.attempts + 1 >= :max), "
                "retry_at = now() + make_interval(secs => CAST(:backoff AS double precision) * (s.attempts + 1)) "
                "WHERE s.done = false RETURNING s.done"
            ),
            {
                "artifact": artifact_id,
                "page": page_id,
                "revision": revision,
                "backoff": backoff_seconds,
                "max": max_attempts,
                "final1": max_attempts <= 1,
            },
        ).first()
        return None if row is None else bool(row[0])

    def next_retry_at(self) -> Any:
        with self.engine.connect() as conn:
            return conn.execute(
                sa.text(
                    "SELECT min(retry_at) FROM artifact_revision_link_scans s WHERE NOT s.done AND EXISTS ("
                    "SELECT 1 FROM artifacts a WHERE a.id = s.artifact_id)"
                )
            ).scalar()

    def outgoing(self, artifact_id: str, page_id: str, revision: int) -> tuple[bool, str | None, builtins.list[str]]:
        with self.engine.connect() as conn:
            scan = (
                conn.execute(
                    sa.text(
                        "SELECT truncation FROM artifact_revision_link_scans "
                        "WHERE artifact_id = :artifact AND page_id = :page AND revision = :revision AND done"
                    ),
                    {"artifact": artifact_id, "page": page_id, "revision": revision},
                )
                .mappings()
                .first()
            )
            if scan is None:
                return False, None, []
            refs = conn.execute(
                sa.text(
                    "SELECT target_ref FROM artifact_revision_links "
                    "WHERE page_id = :page AND revision = :revision ORDER BY ordinal"
                ),
                {"page": page_id, "revision": revision},
            ).scalars()
            return True, scan["truncation"], [str(ref) for ref in refs]

    def displayed_gaps(self, artifact_id: str) -> tuple[int, int]:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT "
                        "count(*) FILTER (WHERE s.page_id IS NULL) AS unscanned, "
                        "count(*) FILTER (WHERE s.truncation IS NOT NULL OR s.unreadable) AS cut "
                        "FROM ("
                        "  SELECT a.home_page_id AS page_id, a.head_version AS revision FROM artifacts a "
                        "  WHERE a.id = :artifact AND a.head_version IS NOT NULL "
                        "  UNION ALL "
                        "  SELECT p.id, p.head_version FROM artifact_pages p "
                        "  WHERE p.artifact_id = :artifact AND p.kind = 'page' AND p.head_version IS NOT NULL "
                        "  AND p.trashed_at IS NULL"
                        ") d LEFT JOIN artifact_revision_link_scans s "
                        "ON s.page_id = d.page_id AND s.revision = d.revision AND s.done"
                    ),
                    {"artifact": artifact_id},
                )
                .mappings()
                .one()
            )
        return int(row["unscanned"]), int(row["cut"])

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

    def page_edges(self, artifact_id: str) -> builtins.list[tuple[str, str]]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT l.page_id AS source, t.target AS target, min(l.ordinal) AS ordinal "
                    "FROM artifact_revision_links l "
                    "JOIN artifact_pages p ON p.artifact_id = l.artifact_id AND p.id = l.page_id "
                    "JOIN artifacts a ON a.id = l.artifact_id "
                    "LEFT JOIN artifact_page_aliases al ON al.artifact_id = l.artifact_id AND al.alias = l.target_ref "
                    "CROSS JOIN LATERAL (SELECT CASE WHEN l.target_ref = 'home' THEN a.home_page_id "
                    "ELSE coalesce(al.page_id, l.target_ref) END AS target) t "
                    "WHERE l.artifact_id = :artifact AND l.page_id <> t.target AND "
                    f"{_DISPLAYED} "
                    "GROUP BY l.page_id, t.target "
                    "ORDER BY l.page_id, ordinal"
                ),
                {"artifact": artifact_id},
            ).mappings()
            return [(str(row["source"]), str(row["target"])) for row in rows]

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
                    "    WHERE s.page_id = a.home_page_id AND s.revision = v.number "
                    "    AND (s.done OR s.retry_at > now())) "
                    "  UNION ALL "
                    "  SELECT p.artifact_id, p.id, pv.number, pv.source_key, (p.head_version = pv.number) "
                    "  FROM artifact_page_versions pv JOIN artifact_pages p ON p.id = pv.page_id "
                    "  WHERE pv.state = 'live' AND p.kind = 'page' AND NOT EXISTS ("
                    "    SELECT 1 FROM artifact_revision_link_scans s "
                    "    WHERE s.page_id = pv.page_id AND s.revision = pv.number "
                    "    AND (s.done OR s.retry_at > now()))"
                    ") u ORDER BY displayed DESC, artifact_id, page_id, revision LIMIT :limit"
                ),
                {"limit": limit + len(skip)},
            ).mappings()
            found = [dict(row) for row in rows if (row["page_id"], int(row["revision"])) not in skip]
        return found[:limit]
