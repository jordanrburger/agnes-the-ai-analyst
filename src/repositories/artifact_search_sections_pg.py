from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.engine import Engine


@dataclass(frozen=True)
class SectionRow:
    page_id: str
    ordinal: int
    heading_path: str
    text: str
    embedding: Sequence[float] | None


def vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


class ArtifactSearchSectionsPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def vector_enabled(self) -> bool:
        with self._engine.connect() as conn:
            kind = conn.execute(
                sa.text(
                    "SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a "
                    "WHERE a.attrelid = to_regclass('artifact_search_sections') AND a.attname = 'embedding' "
                    "AND NOT a.attisdropped"
                )
            ).scalar()
        return bool(kind) and str(kind).startswith("vector")

    def next_generation(self) -> int:
        with self._engine.connect() as conn:
            return int(
                conn.execute(sa.text("SELECT (extract(epoch FROM clock_timestamp()) * 1000000)::bigint")).scalar_one()
            )

    def replace(
        self,
        artifact_id: str,
        *,
        version_number: int,
        fingerprint: str,
        generation: int,
        sections: Sequence[SectionRow],
    ) -> bool:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT pg_advisory_xact_lock(hashtext('artifact_search_sections:' || :id))"),
                {"id": artifact_id},
            )
            stored = conn.execute(
                sa.text("SELECT max(generation) FROM artifact_search_sections WHERE artifact_id = :id"),
                {"id": artifact_id},
            ).scalar()
            if stored is not None and int(stored) >= generation:
                return False
            live = conn.execute(
                sa.text("SELECT 1 FROM artifacts WHERE id = :id FOR KEY SHARE"), {"id": artifact_id}
            ).first()
            if live is None:
                return False
            conn.execute(sa.text("DELETE FROM artifact_search_sections WHERE artifact_id = :id"), {"id": artifact_id})
            rows = [
                {
                    "id": artifact_id,
                    "page": s.page_id,
                    "ordinal": s.ordinal,
                    "version": version_number,
                    "heading": s.heading_path,
                    "text": s.text,
                    "embedding": vector_literal(s.embedding) if s.embedding is not None else None,
                    "fp": fingerprint,
                    "gen": generation,
                }
                for s in sections
            ]
            if rows:
                conn.execute(
                    sa.text(
                        "INSERT INTO artifact_search_sections (artifact_id, page_id, ordinal, version_number, "
                        "heading_path, text, embedding, model_fingerprint, generation, indexed_at) "
                        "VALUES (:id, :page, :ordinal, :version, :heading, :text, CAST(:embedding AS vector), "
                        ":fp, :gen, now())"
                    ),
                    rows,
                )
        return True

    def delete(self, artifact_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM artifact_search_sections WHERE artifact_id = :id"), {"id": artifact_id})

    def stale_ids(self, fingerprint: str, limit: int, exclude: Collection[str] = ()) -> list[str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT p.id FROM artifacts p "
                    "JOIN artifact_versions hv ON hv.artifact_id = p.id AND hv.number = p.head_version "
                    "WHERE hv.state = 'live' AND p.import_state IS NULL AND p.id <> ALL(:exclude) "
                    "AND NOT EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = p.id "
                    "AND s.page_id = '' AND s.version_number = p.head_version AND s.model_fingerprint = :fp) "
                    "ORDER BY p.updated_at DESC, p.id LIMIT :limit"
                ),
                {"fp": fingerprint, "limit": int(limit), "exclude": list(exclude)},
            ).all()
        return [r[0] for r in rows]
