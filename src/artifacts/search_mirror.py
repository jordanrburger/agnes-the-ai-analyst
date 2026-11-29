from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa

KIND = "artifact_section"
WINDOW = 250
BUILD_REQUEST_SECONDS = 600.0

log = logging.getLogger(__name__)

_CURSOR_LOCK = threading.Lock()
_repair_after = ""
_probe_after = ""
_next_build_request = 0.0

_SOURCE_ID = "s.artifact_id || '/' || s.page_id || '#' || s.ordinal"
_HASH = "encode(sha256(convert_to(s.text, 'UTF8')), 'hex')"
_LIVE = "s.model_fingerprint <> ''"

_LATEST = (
    "s.generation = (SELECT max(x.generation) FROM artifact_search_sections x WHERE x.artifact_id = s.artifact_id "
    "AND x.page_id = s.page_id AND x.ordinal = s.ordinal AND x.model_fingerprint <> '')"
)


_SECTION_COLUMNS = (
    "artifact_id",
    "page_id",
    "ordinal",
    "heading_path",
    "text",
    "version_number",
    "page_version",
    "origin",
    "section_id",
    "section_sha256",
    "parser_version",
    "template",
    "generation",
    "model_fingerprint",
)

_SAME_SECTION = (
    "d.owner_ref = s.artifact_id AND s.page_id = d.metadata ->> 'page_id' "
    "AND s.ordinal = CAST(d.metadata ->> 'ordinal' AS integer) "
    f"AND d.source_id = {_SOURCE_ID} AND d.content = s.text"
)


def section_source() -> str:
    columns = ", ".join(f"s.{column}" for column in _SECTION_COLUMNS)
    return (
        f"(SELECT {columns}, i.embedding FROM artifact_search_sections s CROSS JOIN LATERAL "
        "(SELECT COALESCE(CAST(v.embedding AS vector), s.embedding) AS embedding FROM search_documents d "
        "LEFT JOIN search_vectors v ON v.doc_id = d.id AND v.model = s.model_fingerprint "
        f"WHERE d.kind = '{KIND}' AND {_SAME_SECTION} OFFSET 0) i) s"
    )


def nearest_artifacts_sql(model: str, dimensions: int) -> str:
    return (
        "SELECT d.owner_ref AS artifact_id FROM search_vectors v "
        f"JOIN search_documents d ON d.id = v.doc_id AND d.kind = '{KIND}' WHERE v.model = '{model}' "
        f"ORDER BY v.embedding::halfvec({dimensions}) <=> CAST(:qv AS halfvec({dimensions})) LIMIT :ann"
    )


def nearest_sections_sql(model: str, dimensions: int) -> str:
    distance = f"v.embedding::halfvec({dimensions}) <=> CAST(q.v AS halfvec({dimensions}))"
    template = (
        "SELECT t.template FROM artifact_search_sections t WHERE t.artifact_id = d.owner_ref "
        "AND t.page_id = d.metadata ->> 'page_id' AND t.ordinal = CAST(d.metadata ->> 'ordinal' AS integer) "
        f"AND t.model_fingerprint = '{model}'"
    )
    return (
        "SELECT s.artifact_id, s.page_id, s.ordinal, s.version_number, s.page_version, s.model_fingerprint, d.sim "
        f"FROM (SELECT d.owner_ref, d.source_id, d.content, d.metadata, 1 - ({distance}) AS sim FROM search_vectors v "
        f"JOIN search_documents d ON d.id = v.doc_id AND d.kind = '{KIND}' "
        f"WHERE v.model = '{model}' AND d.owner_ref <> :source "
        f"AND NOT (CAST(:skip_templates AS boolean) AND COALESCE(({template}), FALSE)) "
        f"ORDER BY {distance} LIMIT :ann) d "
        "LEFT JOIN LATERAL (SELECT s.artifact_id, s.page_id, s.ordinal, s.version_number, s.page_version, "
        f"s.model_fingerprint FROM artifact_search_sections s WHERE {_SAME_SECTION} "
        f"AND s.model_fingerprint = '{model}' OFFSET 0) s ON TRUE ORDER BY d.sim DESC"
    )


def serving_model(fingerprint: str, dimensions: int) -> str | None:
    from app.switches import switch_value
    from src.repositories import search_index_repo
    from src.repositories.search_index_pg import indexable_model

    if not switch_value("artifact_search_index") or not indexable_model(fingerprint):
        return None
    if search_index_repo().vector_index_dimensions(fingerprint) == int(dimensions):
        return fingerprint
    _request_build(fingerprint, int(dimensions))
    return None


def _request_build(fingerprint: str, dimensions: int) -> None:
    global _next_build_request
    from src.artifacts.links import enqueue_index
    from src.repositories import search_index_repo
    from src.repositories.search_index_pg import HNSW_MAX_DIMENSIONS

    now = time.monotonic()
    with _CURSOR_LOCK:
        if now < _next_build_request:
            return
        _next_build_request = now + BUILD_REQUEST_SECONDS
    try:
        if dimensions <= HNSW_MAX_DIMENSIONS and search_index_repo().model_dimensions(fingerprint) == dimensions:
            enqueue_index()
    except Exception:
        log.exception("artifacts: asking for the search index of %s failed", fingerprint)


def _unbounded(_column: str) -> str:
    return ""


def _span(upper: str | None) -> Callable[[str], str]:
    def clause(column: str) -> str:
        return f" AND {column} > :after" + (f" AND {column} <= :upper" if upper is not None else "")

    return clause


def _doc_of_text(span: Callable[[str], str]) -> str:
    return (
        f"d.kind = :kind AND d.owner_ref = s.artifact_id{span('d.owner_ref')} "
        f"AND d.source_id = {_SOURCE_ID} AND d.content_hash = {_HASH}"
    )


def _surplus_vector(span: Callable[[str], str] = _unbounded) -> str:
    return (
        f"NOT EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = d.owner_ref{span('s.artifact_id')} "
        f"AND s.model_fingerprint = v.model AND s.embedding IS NOT NULL AND {_SOURCE_ID} = d.source_id)"
    )


def _orphan(span: Callable[[str], str] = _unbounded) -> str:
    return (
        f"NOT EXISTS (SELECT 1 FROM artifact_search_sections s WHERE s.artifact_id = d.owner_ref{span('s.artifact_id')} "
        f"AND {_LIVE} AND {_SOURCE_ID} = d.source_id)"
    )


def sync_artifacts(conn: Any, artifact_ids: Sequence[str], *, with_vectors: bool = True) -> None:
    if not artifact_ids:
        return
    params = {"ids": list(artifact_ids), "kind": KIND}
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d, artifact_search_sections s "
            f"WHERE v.doc_id = d.id AND d.kind = :kind AND s.artifact_id = ANY(:ids) AND {_LIVE} "
            f"AND d.source_id = {_SOURCE_ID} AND {_LATEST} AND d.content_hash <> {_HASH}"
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
            "tsv = EXCLUDED.tsv, updated_at = CURRENT_TIMESTAMP "
            "WHERE search_documents.content_hash <> EXCLUDED.content_hash "
            "OR search_documents.owner_ref <> EXCLUDED.owner_ref "
            "OR search_documents.metadata IS DISTINCT FROM EXCLUDED.metadata"
        ),
        params,
    )
    conn.execute(
        sa.text("DELETE FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = ANY(:ids) AND " + _orphan()),
        params,
    )
    if not with_vectors:
        return
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d WHERE v.doc_id = d.id AND d.kind = :kind "
            "AND d.owner_ref = ANY(:ids) AND " + _surplus_vector()
        ),
        params,
    )
    conn.execute(
        sa.text(
            "INSERT INTO search_vectors (doc_id, model, embedding) "
            "SELECT d.id, s.model_fingerprint, s.embedding::real[] FROM artifact_search_sections s "
            f"JOIN search_documents d ON d.kind = :kind AND d.source_id = {_SOURCE_ID} "
            f"WHERE s.artifact_id = ANY(:ids) AND {_LIVE} AND s.embedding IS NOT NULL AND d.content_hash = {_HASH} "
            "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
            "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
        ),
        params,
    )


def delete_all(conn: Any) -> None:
    conn.execute(sa.text("DELETE FROM search_documents WHERE kind = :kind"), {"kind": KIND})


def delete_artifact(conn: Any, artifact_id: str) -> None:
    conn.execute(
        sa.text("DELETE FROM search_documents WHERE kind = :kind AND owner_ref = :id"),
        {"kind": KIND, "id": artifact_id},
    )


def _window_end(conn: Any, after: str) -> str | None:
    row = conn.execute(
        sa.text(
            "SELECT count(*), max(artifact_id) FROM ("
            "SELECT artifact_id FROM ("
            "(SELECT DISTINCT artifact_id FROM artifact_search_sections WHERE artifact_id > :after "
            "ORDER BY artifact_id LIMIT :window) "
            "UNION "
            "(SELECT DISTINCT owner_ref FROM search_documents WHERE kind = :kind AND owner_ref > :after "
            "ORDER BY owner_ref LIMIT :window)) u ORDER BY artifact_id LIMIT :window) w"
        ),
        {"after": after, "kind": KIND, "window": WINDOW},
    ).one()
    return row[1] if row[0] >= WINDOW else None


def _drifted_in(conn: Any, after: str, upper: str | None, limit: int) -> list[str]:
    span = _span(upper)
    doc = _doc_of_text(span)
    unmatched = f"{_LATEST} AND NOT EXISTS (SELECT 1 FROM search_documents d WHERE {doc})"
    no_vector = (
        f"s.embedding IS NOT NULL AND EXISTS (SELECT 1 FROM search_documents d WHERE {doc}) "
        "AND NOT EXISTS (SELECT 1 FROM search_documents d JOIN search_vectors v "
        f"ON v.doc_id = d.id AND v.model = s.model_fingerprint WHERE {doc})"
    )
    meta_drift = (
        f"EXISTS (SELECT 1 FROM search_documents d WHERE {doc} AND {_LATEST} "
        "AND d.metadata ->> 'template' <> s.template::text)"
    )
    stmt = sa.text(
        "SELECT artifact_id FROM ("
        f"SELECT s.artifact_id FROM artifact_search_sections s WHERE {_LIVE}{span('s.artifact_id')} "
        f"AND ({unmatched} OR {no_vector} OR {meta_drift}) "
        f"UNION SELECT d.owner_ref FROM search_documents d WHERE d.kind = :kind{span('d.owner_ref')} "
        f"AND {_orphan(span)} "
        "UNION SELECT d.owner_ref FROM search_vectors v JOIN search_documents d ON d.id = v.doc_id "
        f"WHERE d.kind = :kind{span('d.owner_ref')} AND {_surplus_vector(span)}) o "
        "ORDER BY artifact_id LIMIT :limit"
    )
    params: dict[str, Any] = {"after": after, "kind": KIND, "limit": limit}
    if upper is not None:
        params["upper"] = upper
    return list(conn.execute(stmt, params).scalars())


def _scan(engine: Any, limit: int, after: str) -> tuple[list[str], str]:
    with engine.connect() as conn:
        upper = _window_end(conn, after)
        found = _drifted_in(conn, after, upper, limit)
    return found, (found[-1] if len(found) >= limit else (upper or ""))


def artifacts_out_of_sync(engine: Any, limit: int, after: str | None = None) -> list[str]:
    global _repair_after
    with _CURSOR_LOCK:
        start = _repair_after if after is None else after
    found, resume = _scan(engine, int(limit), start)
    with _CURSOR_LOCK:
        _repair_after = resume
    return found


def drift_window(engine: Any) -> str | None:
    global _probe_after
    with _CURSOR_LOCK:
        start = _probe_after
    found, resume = _scan(engine, 1, start)
    with _CURSOR_LOCK:
        _probe_after = start if found else resume
    return start if found else None
