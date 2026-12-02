from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

KIND = "collection_chunk"
SWITCH = "collections_search_index"

CONTENT_HASH = "encode(sha256(convert_to(COALESCE(c.text, ''), 'UTF8')), 'hex')"

METADATA = (
    "jsonb_build_object('file_id', c.file_id, 'ordinal', c.ordinal, 'section_path', c.section_path, "
    "'page', c.page, 'bbox', c.bbox, 'chunk_metadata', c.metadata)"
)


def fingerprints() -> list[tuple[str | None, str, int]]:
    from src.artifacts.search_models import builtin_config_for, embeddings_config
    from src.ingest.embeddings import BUILTIN_MODELS

    active = embeddings_config()
    found: list[tuple[str | None, str, int]] = []
    for key, (_, dimensions) in BUILTIN_MODELS.items():
        config = builtin_config_for(key)
        if config is None:
            continue
        if active is not None and active.dimensions == dimensions:
            found.append((key if active.builtin else None, active.fingerprint, dimensions))
        else:
            found.append((key, config.fingerprint, dimensions))
    if active is not None and not any(entry[2] == active.dimensions for entry in found):
        found.append((None, active.fingerprint, active.dimensions))
    return found


def reading_index() -> bool:
    from app.switches import switch_value

    return bool(switch_value(SWITCH) and switch_value("search_index_mirror"))


def serving_fingerprint() -> str | None:
    from src.ingest.embeddings import builtin_model_key, is_endpoint_key, key_dimension, search_vector_key

    if not reading_index():
        return None
    key = search_vector_key() or builtin_model_key()
    endpoint = is_endpoint_key(key)
    dimensions = key_dimension(key)
    return next(
        (
            fingerprint
            for model_key, fingerprint, size in fingerprints()
            if size == dimensions and (model_key is None) == endpoint and (endpoint or model_key == key)
        ),
        None,
    )


def word_rows(readable: str, fts_config: str) -> tuple[str, str]:
    if not reading_index():
        return readable, f"to_tsvector('{fts_config}', text)"
    return (
        "(SELECT rc.id, rc.file_id, rc.text, d.tsv FROM search_documents d "
        f"JOIN {readable} ON rc.id = d.source_id AND d.content = COALESCE(rc.text, '') "
        f"WHERE d.kind = '{KIND}') AS w",
        "tsv",
    )


def sync_chunks(conn: Any, chunk_ids: Sequence[str]) -> None:
    if not chunk_ids:
        return
    params = {"ids": list(chunk_ids), "kind": KIND}
    conn.execute(
        sa.text(
            "INSERT INTO search_documents (kind, source_id, owner_ref, content, metadata, content_hash, tsv) "
            "SELECT :kind, c.id, c.corpus_id, COALESCE(c.text, ''), "
            f"{METADATA}, {CONTENT_HASH}, COALESCE(c.tsv, to_tsvector('simple', COALESCE(c.text, ''))) "
            "FROM corpus_chunks c WHERE c.id = ANY(:ids) "
            "ON CONFLICT (kind, source_id) DO UPDATE SET owner_ref = EXCLUDED.owner_ref, "
            "content = EXCLUDED.content, metadata = EXCLUDED.metadata, content_hash = EXCLUDED.content_hash, "
            "tsv = EXCLUDED.tsv, updated_at = CURRENT_TIMESTAMP "
            "WHERE search_documents.content_hash <> EXCLUDED.content_hash "
            "OR search_documents.owner_ref <> EXCLUDED.owner_ref "
            "OR search_documents.metadata IS DISTINCT FROM EXCLUDED.metadata"
        ),
        params,
    )
    sync_chunk_vectors(conn, chunk_ids)


def sync_chunk_vectors(conn: Any, chunk_ids: Sequence[str]) -> None:
    if not chunk_ids:
        return
    params: dict[str, Any] = {"ids": list(chunk_ids), "kind": KIND}
    models = fingerprints()
    held = []
    for i, (key, fingerprint, dimensions) in enumerate(models):
        params.update({f"fp{i}": fingerprint, f"dim{i}": dimensions, f"key{i}": key})
        held.append(
            f"SELECT c.id AS chunk_id, CAST(:fp{i} AS text) AS model FROM corpus_chunks c "
            f"WHERE c.id = ANY(:ids) AND cardinality(c.embedding) = :dim{i}"
        )
        if key is not None:
            held.append(
                f"SELECT cv.chunk_id, CAST(:fp{i} AS text) FROM corpus_chunk_vectors cv "
                f"WHERE cv.chunk_id = ANY(:ids) AND cv.model = :key{i}"
            )
    evidence = " UNION ".join(held) if held else "SELECT NULL::text AS chunk_id, NULL::text AS model WHERE FALSE"
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d "
            "WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = ANY(:ids) AND NOT EXISTS "
            f"(SELECT 1 FROM ({evidence}) e WHERE e.chunk_id = d.source_id AND e.model = v.model)"
        ),
        params,
    )
    for i, (key, _, _) in enumerate(models):
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                f"SELECT d.id, :fp{i}, c.embedding FROM corpus_chunks c "
                "JOIN search_documents d ON d.kind = :kind AND d.source_id = c.id "
                f"WHERE c.id = ANY(:ids) AND c.embedding IS NOT NULL AND cardinality(c.embedding) = :dim{i} "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
                "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
            ),
            params,
        )
        if key is None:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                f"SELECT d.id, :fp{i}, cv.embedding FROM corpus_chunk_vectors cv "
                "JOIN search_documents d ON d.kind = :kind AND d.source_id = cv.chunk_id "
                f"WHERE cv.chunk_id = ANY(:ids) AND cv.model = :key{i} "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
                "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
            ),
            params,
        )


def delete_chunks(conn: Any, chunk_ids: Sequence[str]) -> None:
    if chunk_ids:
        conn.execute(
            sa.text("DELETE FROM search_documents WHERE kind = :kind AND source_id = ANY(:ids)"),
            {"kind": KIND, "ids": list(chunk_ids)},
        )


def move_chunks(conn: Any, chunk_ids: Sequence[str], corpus_id: str) -> None:
    if chunk_ids:
        conn.execute(
            sa.text(
                "UPDATE search_documents SET owner_ref = :corpus, updated_at = CURRENT_TIMESTAMP "
                "WHERE kind = :kind AND source_id = ANY(:ids) AND owner_ref <> :corpus"
            ),
            {"kind": KIND, "ids": list(chunk_ids), "corpus": corpus_id},
        )


def move_corpora(conn: Any, source_ids: Sequence[str], target_id: str) -> None:
    if source_ids:
        conn.execute(
            sa.text(
                "UPDATE search_documents SET owner_ref = :target, updated_at = CURRENT_TIMESTAMP "
                "WHERE kind = :kind AND owner_ref = ANY(:sources)"
            ),
            {"kind": KIND, "sources": list(source_ids), "target": target_id},
        )
