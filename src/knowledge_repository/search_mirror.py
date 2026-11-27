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
        if config is not None:
            found.append((key, config.fingerprint, dimensions))
    return found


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


def sync_chunk_vectors(conn: Any, user_id: str, chunk_ids: Sequence[int]) -> None:
    if chunk_ids:
        _sync_vectors(conn, "c.user_id = :u AND c.id = ANY(:ids)", {"u": user_id, "ids": list(chunk_ids), "kind": KIND})


def _sync_vectors(conn: Any, chunk_filter: str, params: dict[str, Any]) -> None:
    for key, fingerprint, dimensions in _fingerprints():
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
    f"AND d.content_hash = {_HASH})"
)


def owners_out_of_sync(engine: Any, limit: int) -> list[str]:
    stmt = sa.text(
        "SELECT user_id FROM ("
        f"SELECT c.user_id FROM knowledge_repository_chunks c WHERE {_UNMATCHED} "
        "UNION SELECT d.owner_ref FROM search_documents d WHERE d.kind = :kind AND NOT EXISTS ("
        "SELECT 1 FROM knowledge_repository_chunks c WHERE c.user_id = d.owner_ref "
        "AND c.path = d.metadata ->> 'path' AND c.ordinal = (d.metadata ->> 'ordinal')::int)"
        ") o ORDER BY user_id LIMIT :limit"
    )
    with engine.connect() as conn:
        return list(conn.execute(stmt, {"kind": KIND, "limit": int(limit)}).scalars())


def _out_of_sync(conn: Any, user_id: str) -> bool:
    return bool(
        conn.execute(
            sa.text(
                f"SELECT EXISTS (SELECT 1 FROM knowledge_repository_chunks c WHERE c.user_id = :u AND {_UNMATCHED}) "
                "OR EXISTS (SELECT 1 FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = :u AND NOT EXISTS ("
                "SELECT 1 FROM knowledge_repository_chunks c WHERE c.user_id = :u "
                "AND c.path = d.metadata ->> 'path' AND c.ordinal = (d.metadata ->> 'ordinal')::int))"
            ),
            {"u": user_id, "kind": KIND},
        ).scalar()
    )


def sync_owner(engine: Any, user_id: str, seconds: float = SYNC_SECONDS) -> bool:
    with engine.connect() as conn:
        if not _out_of_sync(conn, user_id):
            return True
    started = time.monotonic()
    after = ""
    while True:
        with engine.begin() as conn:
            paths = list(
                conn.execute(
                    sa.text(
                        "SELECT path FROM knowledge_repository_files WHERE user_id = :u AND path > :after "
                        "ORDER BY path LIMIT :n"
                    ),
                    {"u": user_id, "after": after, "n": SYNC_FILES},
                ).scalars()
            )
            if not paths:
                conn.execute(
                    sa.text(
                        "DELETE FROM search_documents d WHERE d.kind = :kind AND d.owner_ref = :u AND NOT EXISTS ("
                        "SELECT 1 FROM knowledge_repository_chunks c WHERE c.user_id = :u "
                        "AND c.path = d.metadata ->> 'path' AND c.ordinal = (d.metadata ->> 'ordinal')::int)"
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
        after = paths[-1]
        if time.monotonic() - started >= seconds:
            return False
