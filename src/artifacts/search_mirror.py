from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa

logger = logging.getLogger(__name__)

KIND = "artifact_section"

_SOURCE_ID = "s.artifact_id || '/' || s.page_id || '#' || s.ordinal"
_HASH = "encode(sha256(convert_to(s.text, 'UTF8')), 'hex')"
_LIVE = "s.model_fingerprint <> ''"

_LATEST = (
    "s.generation = (SELECT max(x.generation) FROM artifact_search_sections x WHERE x.artifact_id = s.artifact_id "
    "AND x.page_id = s.page_id AND x.ordinal = s.ordinal AND x.model_fingerprint <> '')"
)
_DOC_OF_TEXT = f"d.kind = :kind AND d.source_id = {_SOURCE_ID} AND d.content_hash = {_HASH}"
_UNMATCHED = f"{_LATEST} AND NOT EXISTS (SELECT 1 FROM search_documents d WHERE {_DOC_OF_TEXT})"
_NO_VECTOR = (
    f"s.embedding IS NOT NULL AND EXISTS (SELECT 1 FROM search_documents d WHERE {_DOC_OF_TEXT}) "
    "AND NOT EXISTS (SELECT 1 FROM search_documents d JOIN search_vectors v "
    f"ON v.doc_id = d.id AND v.model = s.model_fingerprint WHERE {_DOC_OF_TEXT})"
)
_ORPHAN = (
    "NOT EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = d.owner_ref "
    f"AND {_LIVE} AND {_SOURCE_ID} = d.source_id)"
)


def mirror_safely(conn: Any, action: Callable[[], None]) -> None:
    try:
        with conn.begin_nested():
            action()
    except Exception:
        logger.exception("the search index mirror of the artifact sections could not be updated")


def sync_artifacts(conn: Any, artifact_ids: Sequence[str]) -> None:
    if not artifact_ids:
        return
    params = {"ids": list(artifact_ids), "kind": KIND}
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d, artifact_search_sections s "
            f"WHERE v.doc_id = d.id AND d.kind = :kind AND s.artifact_id = ANY(:ids) AND {_LIVE} "
            f"AND d.source_id = {_SOURCE_ID} AND d.content_hash <> {_HASH}"
        ),
        params,
    )
    conn.execute(
        sa.text(
            "INSERT INTO search_documents (kind, source_id, owner_ref, content, metadata, content_hash, tsv) "
            f"SELECT DISTINCT ON (s.artifact_id, s.page_id, s.ordinal) :kind, {_SOURCE_ID}, s.artifact_id, s.text, "
            "jsonb_build_object('page_id', s.page_id, 'ordinal', s.ordinal, 'heading_path', s.heading_path, "
            "'version_number', s.version_number, 'page_version', s.page_version, 'template', s.template, "
            "'origin', s.origin, 'section_id', s.section_id), "
            f"{_HASH}, to_tsvector('simple', s.text) "
            f"FROM artifact_search_sections s WHERE s.artifact_id = ANY(:ids) AND {_LIVE} "
            "ORDER BY s.artifact_id, s.page_id, s.ordinal, s.generation DESC "
            "ON CONFLICT (kind, source_id) DO UPDATE SET owner_ref = EXCLUDED.owner_ref, "
            "content = EXCLUDED.content, metadata = EXCLUDED.metadata, content_hash = EXCLUDED.content_hash, "
            "tsv = EXCLUDED.tsv, updated_at = CURRENT_TIMESTAMP"
        ),
        params,
    )
    conn.execute(
        sa.text("DELETE FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = ANY(:ids) AND " + _ORPHAN),
        params,
    )
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d WHERE v.doc_id = d.id AND d.kind = :kind "
            "AND d.owner_ref = ANY(:ids) AND NOT EXISTS (SELECT 1 FROM artifact_search_sections s "
            f"WHERE s.artifact_id = d.owner_ref AND s.model_fingerprint = v.model AND s.embedding IS NOT NULL "
            f"AND {_SOURCE_ID} = d.source_id)"
        ),
        params,
    )
    conn.execute(
        sa.text(
            "INSERT INTO search_vectors (doc_id, model, embedding) "
            "SELECT d.id, s.model_fingerprint, s.embedding::real[] FROM artifact_search_sections s "
            f"JOIN search_documents d ON d.kind = :kind AND d.source_id = {_SOURCE_ID} "
            f"WHERE s.artifact_id = ANY(:ids) AND {_LIVE} AND s.embedding IS NOT NULL AND d.content_hash = {_HASH} "
            "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding"
        ),
        params,
    )


def delete_all(conn: Any) -> None:
    conn.execute(sa.text("DELETE FROM search_documents WHERE kind = :kind"), {"kind": KIND})


def artifacts_out_of_sync(engine: Any, limit: int) -> list[str]:
    stmt = sa.text(
        "SELECT artifact_id FROM ("
        "SELECT s.artifact_id FROM artifact_search_sections s "
        f"WHERE {_LIVE} AND ({_UNMATCHED} OR {_NO_VECTOR}) "
        "UNION SELECT d.owner_ref FROM search_documents d WHERE d.kind = :kind AND " + _ORPHAN + ") o "
        "ORDER BY artifact_id LIMIT :limit"
    )
    with engine.connect() as conn:
        return list(conn.execute(stmt, {"kind": KIND, "limit": int(limit)}).scalars())
