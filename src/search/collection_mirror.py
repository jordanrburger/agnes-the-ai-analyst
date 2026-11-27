from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa

KIND = "collection_chunk"

_HASH = "encode(sha256(convert_to(c.text, 'UTF8')), 'hex')"
_HAS_TEXT = "c.text IS NOT NULL AND c.text <> ''"


def _fingerprints() -> list[tuple[str | None, str, int]]:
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


def sync_chunks(conn: Any, chunk_ids: Sequence[str]) -> None:
    if not chunk_ids:
        return
    params = {"ids": list(chunk_ids), "kind": KIND}
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d, corpus_chunks c "
            "WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = c.id AND c.id = ANY(:ids) "
            f"AND d.content_hash <> {_HASH}"
        ),
        params,
    )
    conn.execute(
        sa.text(
            "INSERT INTO search_documents (kind, source_id, owner_ref, content, metadata, content_hash, tsv) "
            "SELECT :kind, c.id, c.corpus_id, c.text, "
            "jsonb_build_object('file_id', c.file_id, 'ordinal', c.ordinal, 'section_path', c.section_path, "
            "'page', c.page), "
            f"{_HASH}, COALESCE(c.tsv, to_tsvector('simple', c.text)) "
            f"FROM corpus_chunks c WHERE c.id = ANY(:ids) AND {_HAS_TEXT} "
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
    models = _fingerprints()
    if models:
        lost = []
        lost_params: dict[str, Any] = {}
        for i, (key, fingerprint, dimensions) in enumerate(models):
            lost.append(
                f"(v.model = :fp{i} AND NOT (COALESCE(cardinality(c.embedding) = :dim{i}, false) OR EXISTS "
                f"(SELECT 1 FROM corpus_chunk_vectors cv WHERE cv.chunk_id = c.id AND cv.model = :key{i})))"
            )
            lost_params.update({f"fp{i}": fingerprint, f"dim{i}": dimensions, f"key{i}": key})
        conn.execute(
            sa.text(
                "DELETE FROM search_vectors v USING search_documents d, corpus_chunks c "
                "WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = c.id AND c.id = ANY(:ids) "
                f"AND ({' OR '.join(lost)})"
            ),
            {**params, **lost_params},
        )
    for key, fingerprint, dimensions in models:
        extra = {**params, "fp": fingerprint, "key": key, "dim": dimensions}
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT d.id, :fp, c.embedding FROM corpus_chunks c "
                "JOIN search_documents d ON d.kind = :kind AND d.source_id = c.id "
                "WHERE c.id = ANY(:ids) AND c.embedding IS NOT NULL AND cardinality(c.embedding) = :dim "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
                "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
            ),
            extra,
        )
        if key is None:
            continue
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT d.id, :fp, cv.embedding FROM corpus_chunk_vectors cv "
                "JOIN corpus_chunks c ON c.id = cv.chunk_id "
                "JOIN search_documents d ON d.kind = :kind AND d.source_id = c.id "
                "WHERE c.id = ANY(:ids) AND cv.model = :key "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
                "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
            ),
            extra,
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
