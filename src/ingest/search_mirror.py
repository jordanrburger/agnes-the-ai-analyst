from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.search.index_mirror import builtin_fingerprints

KIND = "collection_chunk"
BATCH = 1000
BLOCK = 20000
LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "30s"
BUSY_STATES = frozenset({"55P03", "40P01"})

_HASH = "encode(sha256(convert_to(COALESCE(c.text, ''), 'UTF8')), 'hex')"
_UPSERT_VECTOR = (
    "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding "
    "WHERE search_vectors.embedding IS DISTINCT FROM EXCLUDED.embedding"
)


@dataclass(frozen=True)
class Model:
    fingerprint: str
    dimensions: int
    inline: bool
    key: str | None


@dataclass(frozen=True)
class Window:
    drifted: list[str]
    upper: str | None


@dataclass(frozen=True)
class Block:
    clean: bool
    upper: str | None


def active_models() -> list[Model]:
    from src.artifacts.search_models import endpoint_embeddings_config

    endpoint = endpoint_embeddings_config()
    found: dict[str, Model] = {}
    for key, fingerprint, dimensions in builtin_fingerprints():
        found[fingerprint] = Model(fingerprint, dimensions, endpoint is None, key)
    if endpoint is not None:
        known = found.get(endpoint.fingerprint)
        found[endpoint.fingerprint] = Model(
            endpoint.fingerprint, endpoint.dimensions, True, known.key if known else None
        )
    return list(found.values())


def _model_params(models: Sequence[Model]) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for i, model in enumerate(models):
        params.update({f"fp{i}": model.fingerprint, f"dim{i}": model.dimensions, f"key{i}": model.key})
    return params


def _expected(i: int, model: Model) -> str:
    parts = []
    if model.inline:
        parts.append(f"COALESCE(cardinality(c.embedding) = :dim{i}, false)")
    if model.key:
        parts.append(f"EXISTS (SELECT 1 FROM corpus_chunk_vectors cv WHERE cv.chunk_id = c.id AND cv.model = :key{i})")
    return f"({' OR '.join(parts)})" if parts else "false"


def _present(i: int) -> str:
    return (
        "EXISTS (SELECT 1 FROM search_vectors v JOIN search_documents dv ON dv.id = v.doc_id "
        f"WHERE dv.kind = :kind AND dv.source_id = c.id AND v.model = :fp{i})"
    )


def lock_chunks(conn: Any, chunk_ids: Sequence[str]) -> None:
    conn.execute(
        sa.text("SELECT 1 FROM corpus_chunks WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"), {"ids": list(chunk_ids)}
    )


def lock_collections(conn: Any, corpus_ids: Sequence[str]) -> None:
    conn.execute(
        sa.text(
            "SELECT count(*) FROM (SELECT 1 FROM corpus_chunks WHERE corpus_id = ANY(:corpus_ids) "
            "ORDER BY id FOR UPDATE) locked"
        ),
        {"corpus_ids": list(corpus_ids)},
    )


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
            "SELECT :kind, c.id, c.corpus_id, COALESCE(c.text, ''), "
            "jsonb_build_object('file_id', c.file_id, 'ordinal', c.ordinal, 'section_path', c.section_path, "
            "'page', c.page, 'bbox', c.bbox, 'chunk_metadata', c.metadata), "
            f"{_HASH}, COALESCE(c.tsv, to_tsvector('simple', COALESCE(c.text, ''))) "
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
    conn.execute(
        sa.text(
            "DELETE FROM search_documents d WHERE d.kind = :kind AND d.source_id = ANY(:ids) "
            "AND NOT EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.id = d.source_id)"
        ),
        params,
    )
    sync_chunk_vectors(conn, chunk_ids)


def sync_chunk_vectors(conn: Any, chunk_ids: Sequence[str]) -> None:
    models = active_models()
    if not chunk_ids or not models:
        return
    params = {"ids": list(chunk_ids), "kind": KIND, **_model_params(models)}
    lost = " OR ".join(f"(v.model = :fp{i} AND NOT {_expected(i, model)})" for i, model in enumerate(models))
    conn.execute(
        sa.text(
            "DELETE FROM search_vectors v USING search_documents d, corpus_chunks c "
            f"WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = c.id AND c.id = ANY(:ids) AND ({lost})"
        ),
        params,
    )
    for i, model in enumerate(models):
        if model.inline:
            held = (
                " AND NOT EXISTS (SELECT 1 FROM corpus_chunk_vectors cv WHERE cv.chunk_id = c.id "
                f"AND cv.model = :key{i})"
                if model.key
                else ""
            )
            conn.execute(
                sa.text(
                    "INSERT INTO search_vectors (doc_id, model, embedding) "
                    f"SELECT d.id, :fp{i}, c.embedding FROM corpus_chunks c "
                    "JOIN search_documents d ON d.kind = :kind AND d.source_id = c.id "
                    f"WHERE c.id = ANY(:ids) AND cardinality(c.embedding) = :dim{i}{held} {_UPSERT_VECTOR}"
                ),
                params,
            )
        if model.key:
            conn.execute(
                sa.text(
                    "INSERT INTO search_vectors (doc_id, model, embedding) "
                    f"SELECT d.id, :fp{i}, cv.embedding FROM corpus_chunk_vectors cv "
                    "JOIN corpus_chunks c ON c.id = cv.chunk_id "
                    "JOIN search_documents d ON d.kind = :kind AND d.source_id = c.id "
                    f"WHERE c.id = ANY(:ids) AND cv.model = :key{i} {_UPSERT_VECTOR}"
                ),
                params,
            )


def move_collections(conn: Any, sources: Sequence[str], target: str) -> None:
    conn.execute(
        sa.text(
            "UPDATE search_documents SET owner_ref = :target, updated_at = CURRENT_TIMESTAMP "
            "WHERE kind = :kind AND owner_ref = ANY(:sources) AND owner_ref <> :target"
        ),
        {"kind": KIND, "sources": list(sources), "target": target},
    )


def scan_window(conn: Any, after: str) -> Window:
    count, upper = conn.execute(
        sa.text(
            "SELECT count(*), max(id) FROM (SELECT id FROM ("
            "(SELECT id FROM corpus_chunks WHERE id > :after ORDER BY id LIMIT :n) UNION "
            "(SELECT source_id FROM search_documents WHERE kind = :kind AND source_id > :after "
            "ORDER BY source_id LIMIT :n)) u ORDER BY id LIMIT :n) w"
        ),
        {"after": after, "kind": KIND, "n": BATCH},
    ).one()
    if not count:
        return Window([], None)
    end = upper if count >= BATCH else None
    models = active_models()
    drift = "".join(f" OR ({_expected(i, m)} <> {_present(i)})" for i, m in enumerate(models))
    chunk_span = " AND c.id <= :upper" if end is not None else ""
    doc_span = " AND d.source_id <= :upper" if end is not None else ""
    params: dict[str, Any] = {"after": after, "kind": KIND, **_model_params(models)}
    if end is not None:
        params["upper"] = end
    drifted = conn.execute(
        sa.text(
            "SELECT id FROM ("
            f"SELECT c.id FROM corpus_chunks c WHERE c.id > :after{chunk_span} AND (NOT EXISTS ("
            "SELECT 1 FROM search_documents d WHERE d.kind = :kind AND d.source_id = c.id "
            f"AND d.owner_ref = c.corpus_id AND d.content_hash = {_HASH}){drift}) "
            "UNION "
            f"SELECT d.source_id FROM search_documents d WHERE d.kind = :kind AND d.source_id > :after{doc_span} "
            "AND NOT EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.id = d.source_id)"
            ") x ORDER BY id"
        ),
        params,
    ).scalars()
    return Window(list(drifted), end)


def repair(engine: Any, chunk_ids: Sequence[str]) -> bool:
    try:
        with engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
            conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
            lock_chunks(conn, chunk_ids)
            sync_chunks(conn, chunk_ids)
    except sa.exc.OperationalError as exc:
        if getattr(exc.orig, "sqlstate", None) in BUSY_STATES:
            return False
        raise
    return True


def scan(engine: Any, after: str) -> Window:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        return scan_window(conn, after)


def scan_block(engine: Any, after: str) -> Block:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        upper = conn.execute(
            sa.text("SELECT id FROM corpus_chunks WHERE id > :after ORDER BY id OFFSET :skip LIMIT 1"),
            {"after": after, "skip": BLOCK - 1},
        ).scalar()
        chunk_bound = " AND id <= :upper" if upper is not None else ""
        doc_bound = " AND source_id <= :upper" if upper is not None else ""
        params: dict[str, Any] = {"after": after, "kind": KIND}
        if upper is not None:
            params["upper"] = upper
        chunks = conn.execute(
            sa.text(f"SELECT count(*) FROM corpus_chunks WHERE id > :after{chunk_bound}"), params
        ).scalar()
        docs = conn.execute(
            sa.text(f"SELECT count(*) FROM search_documents WHERE kind = :kind AND source_id > :after{doc_bound}"),
            params,
        ).scalar()
    return Block(chunks == docs, upper)
