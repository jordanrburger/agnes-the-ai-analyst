from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa

from src.search import collection_mirror

BATCH = 1000
BLOCK = 20000
LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "30s"


@dataclass(frozen=True)
class Window:
    drifted: list[str]
    upper: str | None


@dataclass(frozen=True)
class Block:
    clean: bool
    upper: str | None


def lock_chunks(conn: Any, chunk_ids: Sequence[str]) -> list[str]:
    return list(
        conn.execute(
            sa.text("SELECT id FROM corpus_chunks WHERE id = ANY(:ids) ORDER BY id FOR NO KEY UPDATE"),
            {"ids": list(chunk_ids)},
        ).scalars()
    )


def _vector_drift(params: dict[str, Any]) -> str:
    models = collection_mirror.fingerprints()
    params["fps"] = [fingerprint for _, fingerprint, _ in models]
    clauses = [
        " OR EXISTS (SELECT 1 FROM search_vectors sv JOIN search_documents ds ON ds.id = sv.doc_id "
        "WHERE ds.kind = :kind AND ds.source_id = c.id AND NOT (sv.model = ANY(CAST(:fps AS text[]))))"
    ]
    for i, (key, fingerprint, dimensions) in enumerate(models):
        params.update({f"fp{i}": fingerprint, f"dim{i}": dimensions, f"key{i}": key})
        held = f"COALESCE(cardinality(c.embedding) = :dim{i}, false)"
        if key is not None:
            held += (
                f" OR EXISTS (SELECT 1 FROM corpus_chunk_vectors cv WHERE cv.chunk_id = c.id AND cv.model = :key{i})"
            )
        mirrored = (
            "EXISTS (SELECT 1 FROM search_vectors v JOIN search_documents dv ON dv.id = v.doc_id "
            f"WHERE dv.kind = :kind AND dv.source_id = c.id AND v.model = :fp{i})"
        )
        clauses.append(f" OR (({held}) <> {mirrored})")
    return "".join(clauses)


def scan_window(conn: Any, after: str) -> Window:
    kind = collection_mirror.KIND
    count, upper = conn.execute(
        sa.text(
            "SELECT count(*), max(id) FROM (SELECT id FROM ("
            "(SELECT id FROM corpus_chunks WHERE id > :after ORDER BY id LIMIT :n) UNION "
            "(SELECT source_id FROM search_documents WHERE kind = :kind AND source_id > :after "
            "ORDER BY source_id LIMIT :n)) u ORDER BY id LIMIT :n) w"
        ),
        {"after": after, "kind": kind, "n": BATCH},
    ).one()
    if not count:
        return Window([], None)
    end = upper if count >= BATCH else None
    chunk_span = " AND c.id <= :upper" if end is not None else ""
    doc_span = " AND d.source_id <= :upper" if end is not None else ""
    params: dict[str, Any] = {"after": after, "kind": kind}
    if end is not None:
        params["upper"] = end
    drift = _vector_drift(params)
    drifted = conn.execute(
        sa.text(
            "SELECT id FROM ("
            f"SELECT c.id FROM corpus_chunks c WHERE c.id > :after{chunk_span} AND (NOT EXISTS ("
            "SELECT 1 FROM search_documents d WHERE d.kind = :kind AND d.source_id = c.id "
            f"AND d.owner_ref = c.corpus_id AND d.content_hash = {collection_mirror.CONTENT_HASH} "
            f"AND d.metadata IS NOT DISTINCT FROM {collection_mirror.METADATA}){drift}) "
            "UNION "
            f"SELECT d.source_id FROM search_documents d WHERE d.kind = :kind AND d.source_id > :after{doc_span} "
            "AND NOT EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.id = d.source_id)"
            ") x ORDER BY id"
        ),
        params,
    ).scalars()
    return Window(list(drifted), end)


def repair(engine: Any, chunk_ids: Sequence[str]) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        present = lock_chunks(conn, chunk_ids)
        collection_mirror.delete_chunks(conn, sorted(set(chunk_ids) - set(present)))
        collection_mirror.sync_chunks(conn, present)


def scan(engine: Any, after: str) -> Window:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        return scan_window(conn, after)


def has_documents(engine: Any) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                sa.text("SELECT EXISTS (SELECT 1 FROM search_documents WHERE kind = :kind)"),
                {"kind": collection_mirror.KIND},
            ).scalar()
        )


def scan_removals(engine: Any, after: str) -> Window:
    params: dict[str, Any] = {"after": after, "kind": collection_mirror.KIND, "n": BATCH}
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        rows = conn.execute(
            sa.text(
                "SELECT d.source_id, NOT EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.id = d.source_id "
                "AND c.corpus_id = d.owner_ref) AS stale FROM search_documents d "
                "WHERE d.kind = :kind AND d.source_id > :after ORDER BY d.source_id LIMIT :n"
            ),
            params,
        ).all()
    upper = rows[-1].source_id if len(rows) >= BATCH else None
    return Window([row.source_id for row in rows if row.stale], upper)


def repair_removals(engine: Any, chunk_ids: Sequence[str]) -> None:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        present = lock_chunks(conn, chunk_ids)
        collection_mirror.delete_chunks(conn, sorted(set(chunk_ids) - set(present)))
        conn.execute(
            sa.text(
                "UPDATE search_documents d SET owner_ref = c.corpus_id, updated_at = CURRENT_TIMESTAMP "
                "FROM corpus_chunks c WHERE d.kind = :kind AND d.source_id = c.id AND c.id = ANY(:ids) "
                "AND d.owner_ref <> c.corpus_id"
            ),
            {"kind": collection_mirror.KIND, "ids": present},
        )


def scan_block(engine: Any, after: str) -> Block:
    with engine.begin() as conn:
        conn.execute(sa.text(f"SET LOCAL statement_timeout = '{STATEMENT_TIMEOUT}'"))
        upper = conn.execute(
            sa.text("SELECT id FROM corpus_chunks WHERE id > :after ORDER BY id OFFSET :skip LIMIT 1"),
            {"after": after, "skip": BLOCK - 1},
        ).scalar()
        chunk_bound = " AND id <= :upper" if upper is not None else ""
        doc_bound = " AND source_id <= :upper" if upper is not None else ""
        params: dict[str, Any] = {"after": after, "kind": collection_mirror.KIND}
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
