from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.repositories.artifact_previews_pg import rendered_lateral

_RENDERED_SHOWN = (
    "(rendered.preview_cover_key IS NOT NULL AND a.status <> 'trashed' "
    "AND COALESCE(a.data_mode, 'none') IN ('none', 'shared') "
    "AND NOT (a.password_hash IS NOT NULL AND a.visibility = 'public') "
    "AND rendered.preview_data_generation = a.data_generation "
    "AND rendered.preview_data_mode = COALESCE(a.data_mode, 'none') "
    "AND rendered.preview_data_identity_user_id IS NOT DISTINCT FROM a.data_identity_user_id "
    "AND rendered.preview_public_snapshot_allowed = COALESCE(a.public_snapshot_allowed, FALSE))"
)


class ArtifactThumbsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def replace(self, artifact_id: str, rows: list[dict[str, Any]], still_current: Callable[[], bool]) -> bool:
        with self.engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
                {"k": f"artifact_thumbs:{artifact_id}"},
            )
            if not still_current():
                return False
            conn.execute(sa.text("DELETE FROM artifact_thumbs WHERE artifact_id = :a"), {"a": artifact_id})
            if rows:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_thumbs "
                        "(artifact_id, width, sha256, version_number, source, cover_sha256, placeholder, webp, updated_at) "
                        "SELECT CAST(:a AS varchar), CAST(:w AS integer), CAST(:s AS varchar), CAST(:v AS integer), "
                        "CAST(:src AS varchar), CAST(:d AS varchar), CAST(:p AS varchar), CAST(:webp AS bytea), now() "
                        "WHERE EXISTS (SELECT 1 FROM artifacts WHERE id = CAST(:a AS varchar))"
                    ),
                    [
                        {
                            "a": artifact_id,
                            "w": int(row["width"]),
                            "s": row["sha256"],
                            "v": row.get("version_number"),
                            "src": row["source"],
                            "d": row["cover_sha256"],
                            "p": row["placeholder"],
                            "webp": row["webp"],
                        }
                        for row in rows
                    ],
                )
        return True

    def delete(self, artifact_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_thumbs WHERE artifact_id = :a"), {"a": artifact_id})

    def summaries(self, artifact_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
        ids = sorted(set(artifact_ids))
        if not ids:
            return {}
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT artifact_id, width, sha256, version_number, source, cover_sha256, placeholder "
                        "FROM artifact_thumbs WHERE artifact_id = ANY(:ids) ORDER BY artifact_id, width DESC"
                    ),
                    {"ids": ids},
                )
                .mappings()
                .all()
            )
        out: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            out.setdefault(row["artifact_id"], []).append(dict(row))
        return out

    def hashes(self, artifact_ids: Iterable[str], width: int) -> dict[str, dict[str, Any]]:
        ids = sorted(set(artifact_ids))
        if not ids:
            return {}
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT artifact_id, sha256, version_number, source, cover_sha256 FROM artifact_thumbs "
                        "WHERE artifact_id = ANY(:ids) AND width = :w"
                    ),
                    {"ids": ids, "w": int(width)},
                )
                .mappings()
                .all()
            )
        return {row["artifact_id"]: dict(row) for row in rows}

    def images(self, wanted: dict[str, str], width: int) -> dict[str, bytes]:
        if not wanted:
            return {}
        ids = sorted(wanted)
        with self.engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT artifact_id, sha256, webp FROM artifact_thumbs WHERE artifact_id = ANY(:ids) AND width = :w"
                ),
                {"ids": ids, "w": int(width)},
            ).all()
        return {row[0]: bytes(row[2]) for row in rows if wanted.get(row[0]) == row[1]}

    def get(self, artifact_id: str, width: int) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    sa.text(
                        "SELECT artifact_id, width, sha256, version_number, source, cover_sha256, webp "
                        "FROM artifact_thumbs WHERE artifact_id = :a AND width = :w"
                    ),
                    {"a": artifact_id, "w": int(width)},
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return {**dict(row), "webp": bytes(row["webp"])}

    def needing_refresh(self, limit: int, widths: Iterable[int], exclude: Iterable[str] = ()) -> list[str]:
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    sa.text(
                        "WITH cur AS ("
                        "SELECT a.id, a.updated_at, a.head_version, "
                        "CASE WHEN a.cover_key IS NOT NULL THEN 'author' "
                        "WHEN v.cover_key IS NOT NULL THEN 'extracted' "
                        f"WHEN {_RENDERED_SHOWN} THEN 'rendered' END AS source, "
                        "CASE WHEN a.cover_key IS NOT NULL THEN a.cover_sha256 "
                        "WHEN v.cover_key IS NOT NULL THEN v.cover_sha256 "
                        f"WHEN {_RENDERED_SHOWN} THEN rendered.preview_cover_sha256 END AS digest "
                        "FROM artifacts a "
                        "LEFT JOIN artifact_versions v ON v.artifact_id = a.id AND v.number = a.head_version "
                        f"{rendered_lateral('a')} "
                        "WHERE a.import_state IS NULL AND NOT (a.id = ANY(:ex))) "
                        "SELECT c.id FROM cur c WHERE "
                        "(c.source IS NOT NULL AND EXISTS (SELECT 1 FROM unnest(CAST(:w AS integer[])) AS w(width) "
                        "WHERE NOT EXISTS (SELECT 1 FROM artifact_thumbs t WHERE t.artifact_id = c.id "
                        "AND t.width = w.width AND t.source = c.source "
                        "AND t.cover_sha256 IS NOT DISTINCT FROM c.digest "
                        "AND t.version_number IS NOT DISTINCT FROM c.head_version))) "
                        "OR EXISTS (SELECT 1 FROM artifact_thumbs t WHERE t.artifact_id = c.id AND ("
                        "c.source IS NULL OR t.source <> c.source "
                        "OR t.cover_sha256 IS DISTINCT FROM c.digest "
                        "OR t.version_number IS DISTINCT FROM c.head_version "
                        "OR NOT (t.width = ANY(CAST(:w AS integer[]))))) "
                        "ORDER BY c.updated_at DESC NULLS LAST, c.id LIMIT :n"
                    ),
                    {"n": int(limit), "w": sorted({int(w) for w in widths}), "ex": sorted(set(exclude))},
                ).scalars()
            )
