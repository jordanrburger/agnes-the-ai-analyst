from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import Any

import sqlalchemy as sa

logger = logging.getLogger(__name__)

KIND = "note_chunk"
SYNC_FILES = 100
SYNC_SECONDS = 60.0
LOCK_TIMEOUT = "5s"

_SOURCE_ID = "c.user_id || '/' || c.path || '#' || c.ordinal"
_HASH = "encode(sha256(convert_to(c.text, 'UTF8')), 'hex')"


def mirror_safely(conn: Any, action: Callable[[], None]) -> None:
    try:
        with conn.begin_nested():
            action()
    except Exception:
        logger.exception("the search index mirror of the notes could not be updated")


def _fingerprints() -> list[tuple[str, str, int]]:
    from src.artifacts.search_models import builtin_config_for
    from src.ingest.embeddings import BUILTIN_MODELS

    found = []
    for key, (_, dimensions) in BUILTIN_MODELS.items():
        config = builtin_config_for(key)
        if config is not None and not config.revision:
            found.append((key, config.fingerprint, dimensions))
    return found


def chunk_source(model_key: str) -> tuple[str, dict[str, Any]]:
    fingerprint = next((fingerprint for key, fingerprint, _ in _fingerprints() if key == model_key), None)
    text = (
        "(SELECT d.id, d.owner_ref AS user_id, d.metadata ->> 'path' AS path, "
        "(d.metadata ->> 'ordinal')::int AS ordinal, live.section_path, "
        "d.content AS text, d.tsv, v.embedding, d.metadata FROM search_documents d "
        "JOIN knowledge_repository_chunks live ON live.user_id = d.owner_ref "
        "AND live.path = d.metadata ->> 'path' AND live.ordinal = (d.metadata ->> 'ordinal')::int "
        "AND live.text = d.content "
        "LEFT JOIN search_vectors v ON v.doc_id = d.id AND v.model = :fingerprint "
        "WHERE d.kind = :kind AND d.owner_ref = :u) c"
    )
    return text, {"kind": KIND, "fingerprint": fingerprint}


LABEL_MATCHES = (
    "c.metadata ->> 'visibility' = f.visibility AND c.metadata ->> 'federation_scope' = f.federation_scope "
    "AND c.metadata -> 'principals' = COALESCE(f.label -> 'federation_scope', '[]'::jsonb)"
)


def sync_paths(conn: Any, user_id: str, paths: Sequence[str]) -> None:
    if not paths:
        return
    params = {"u": user_id, "p": list(paths), "kind": KIND}
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d, knowledge_repository_chunks c "
            "WHERE v.doc_id = d.id AND d.kind = :kind AND d.owner_ref = :u AND c.user_id = :u "
            f"AND c.path = ANY(:p) AND d.source_id = {_SOURCE_ID} AND d.content_hash <> {_HASH}"
        ),
        params,
    )
    conn.execute(
        sa.text(
            "INSERT INTO search_documents (kind, source_id, owner_ref, content, metadata, content_hash, tsv) "
            f"SELECT :kind, {_SOURCE_ID}, c.user_id, c.text, "
            "jsonb_build_object('path', c.path, 'ordinal', c.ordinal, 'section_path', c.section_path, "
            "'title', f.title, 'type', f.type, 'visibility', f.visibility, "
            "'federation_scope', f.federation_scope, "
            "'principals', COALESCE(f.label -> 'federation_scope', '[]'::jsonb)), "
            f"{_HASH}, c.tsv "
            "FROM knowledge_repository_chunks c "
            "JOIN knowledge_repository_files f ON f.user_id = c.user_id AND f.path = c.path "
            "WHERE c.user_id = :u AND c.path = ANY(:p) "
            "ON CONFLICT (kind, source_id) DO UPDATE SET owner_ref = EXCLUDED.owner_ref, "
            "content = EXCLUDED.content, metadata = EXCLUDED.metadata, content_hash = EXCLUDED.content_hash, "
            "tsv = EXCLUDED.tsv, updated_at = CURRENT_TIMESTAMP"
        ),
        params,
    )
    conn.execute(
        sa.text(
            "DELETE FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = :u "
            "AND d.metadata ->> 'path' = ANY(:p) AND NOT EXISTS (SELECT 1 FROM knowledge_repository_chunks c "
            "WHERE c.user_id = :u AND c.path = d.metadata ->> 'path' AND c.ordinal = (d.metadata ->> 'ordinal')::int)"
        ),
        params,
    )
    _sync_vectors(conn, "c.user_id = :u AND c.path = ANY(:p)", params)


def sync_chunk_vectors(conn: Any, chunk_ids: Sequence[int]) -> None:
    if chunk_ids:
        _sync_vectors(conn, "c.id = ANY(:ids)", {"ids": list(chunk_ids), "kind": KIND})


def _sync_vectors(conn: Any, chunk_filter: str, params: dict[str, Any]) -> None:
    models = _fingerprints()
    if models:
        lost = []
        lost_params: dict[str, Any] = {}
        for i, (key, fingerprint, dimensions) in enumerate(models):
            lost.append(
                f"(v.model = :fp{i} AND NOT (COALESCE(cardinality(c.embedding) = :dim{i}, false) OR EXISTS (SELECT 1 "
                f"FROM knowledge_repository_chunk_vectors cv WHERE cv.chunk_id = c.id AND cv.model = :key{i})))"
            )
            lost_params.update({f"fp{i}": fingerprint, f"dim{i}": dimensions, f"key{i}": key})
        conn.execute(
            sa.text(
                "DELETE FROM search_vectors v USING search_documents d, knowledge_repository_chunks c "
                f"WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = {_SOURCE_ID} AND {chunk_filter} "
                f"AND ({' OR '.join(lost)})"
            ),
            {**params, **lost_params},
        )
    for key, fingerprint, dimensions in models:
        extra = {**params, "fp": fingerprint, "key": key, "dim": dimensions}
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT d.id, :fp, c.embedding FROM knowledge_repository_chunks c "
                f"JOIN search_documents d ON d.kind = :kind AND d.source_id = {_SOURCE_ID} "
                f"WHERE {chunk_filter} AND c.embedding IS NOT NULL AND cardinality(c.embedding) = :dim "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding"
            ),
            extra,
        )
        conn.execute(
            sa.text(
                "INSERT INTO search_vectors (doc_id, model, embedding) "
                "SELECT d.id, :fp, cv.embedding FROM knowledge_repository_chunk_vectors cv "
                "JOIN knowledge_repository_chunks c ON c.id = cv.chunk_id "
                f"JOIN search_documents d ON d.kind = :kind AND d.source_id = {_SOURCE_ID} "
                f"WHERE {chunk_filter} AND cv.model = :key "
                "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding"
            ),
            extra,
        )


def delete_owner(conn: Any, user_id: str) -> None:
    conn.execute(
        sa.text("DELETE FROM search_documents WHERE kind = :kind AND owner_ref = :u"), {"kind": KIND, "u": user_id}
    )


_UNMATCHED = (
    f"NOT EXISTS (SELECT 1 FROM search_documents d WHERE d.kind = :kind AND d.source_id = {_SOURCE_ID} "
    f"AND d.content_hash = {_HASH} AND d.metadata ->> 'visibility' = f.visibility "
    "AND d.metadata ->> 'federation_scope' = f.federation_scope "
    "AND d.metadata -> 'principals' = COALESCE(f.label -> 'federation_scope', '[]'::jsonb))"
)
_CHUNKS_OF_FILES = (
    "FROM knowledge_repository_chunks c JOIN knowledge_repository_files f ON f.user_id = c.user_id AND f.path = c.path"
)
_ORPHAN_DOCS = (
    "NOT EXISTS (SELECT 1 FROM knowledge_repository_chunks c WHERE c.user_id = d.owner_ref "
    "AND c.path = d.metadata ->> 'path' AND c.ordinal = (d.metadata ->> 'ordinal')::int)"
)


def owners_out_of_sync(engine: Any, limit: int) -> list[str]:
    stmt = sa.text(
        "SELECT user_id FROM ("
        f"SELECT c.user_id {_CHUNKS_OF_FILES} WHERE {_UNMATCHED} "
        f"UNION SELECT d.owner_ref FROM search_documents d WHERE d.kind = :kind AND {_ORPHAN_DOCS}"
        ") o ORDER BY user_id LIMIT :limit"
    )
    with engine.connect() as conn:
        return list(conn.execute(stmt, {"kind": KIND, "limit": int(limit)}).scalars())


def sync_owner(engine: Any, user_id: str, seconds: float = SYNC_SECONDS) -> bool:
    started = time.monotonic()
    after = ""
    while True:
        try:
            with engine.begin() as conn:
                conn.execute(sa.text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
                paths = list(
                    conn.execute(
                        sa.text(
                            f"SELECT DISTINCT c.path {_CHUNKS_OF_FILES} WHERE c.user_id = :u AND c.path > :after "
                            f"AND {_UNMATCHED} ORDER BY c.path LIMIT :n"
                        ),
                        {"u": user_id, "after": after, "n": SYNC_FILES, "kind": KIND},
                    ).scalars()
                )
                if not paths:
                    conn.execute(
                        sa.text(
                            f"DELETE FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = :u "
                            f"AND {_ORPHAN_DOCS}"
                        ),
                        {"kind": KIND, "u": user_id},
                    )
                    return True
                conn.execute(
                    sa.text(
                        "SELECT 1 FROM knowledge_repository_files WHERE user_id = :u AND path = ANY(:p) "
                        "ORDER BY path FOR UPDATE"
                    ),
                    {"u": user_id, "p": paths},
                )
                sync_paths(conn, user_id, paths)
        except sa.exc.OperationalError as exc:
            if getattr(exc.orig, "sqlstate", None) == "55P03":
                return False
            raise
        after = paths[-1]
        if time.monotonic() - started >= seconds:
            return False
