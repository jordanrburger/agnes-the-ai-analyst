from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import sqlalchemy as sa
from sqlalchemy import Engine

from src.search.index_scope import DocumentScope

BATCH = 500
VECTOR_SCAN_CAP = 50000

_DOC_COLUMNS = "d.id, d.kind, d.source_id, d.owner_ref, d.content, d.metadata"


def _batches(rows: Sequence[Any], size: int = BATCH) -> Iterable[Sequence[Any]]:
    for start in range(0, len(rows), size):
        yield rows[start : start + size]


class SearchIndexPgRepository:
    def __init__(self, engine: Engine):
        self._engine = engine

    def upsert_documents(self, kind: str, rows: Sequence[dict[str, Any]]) -> dict[str, int]:
        latest = {row["source_id"]: row for row in rows}
        ids: dict[str, int] = {}
        with self._engine.begin() as conn:
            for batch in _batches(list(latest.values())):
                params = {
                    "kind": kind,
                    "source_ids": [r["source_id"] for r in batch],
                    "owner_refs": [r.get("owner_ref", "") for r in batch],
                    "contents": [r["content"] for r in batch],
                    "metadata": [json.dumps(r.get("metadata") or {}) for r in batch],
                    "hashes": [r["content_hash"] for r in batch],
                }
                conn.execute(
                    sa.text(
                        "DELETE FROM search_vectors v USING search_documents d, "
                        "unnest(CAST(:source_ids AS text[]), CAST(:hashes AS text[])) AS u(source_id, content_hash) "
                        "WHERE v.doc_id = d.id AND d.kind = :kind AND d.source_id = u.source_id "
                        "AND d.content_hash <> u.content_hash"
                    ),
                    params,
                )
                result = conn.execute(
                    sa.text(
                        "INSERT INTO search_documents (kind, source_id, owner_ref, content, metadata, content_hash, tsv) "
                        "SELECT :kind, u.source_id, u.owner_ref, u.content, CAST(u.metadata AS jsonb), "
                        "u.content_hash, to_tsvector('simple', u.content) "
                        "FROM unnest(CAST(:source_ids AS text[]), CAST(:owner_refs AS text[]), "
                        "CAST(:contents AS text[]), CAST(:metadata AS text[]), CAST(:hashes AS text[])) "
                        "AS u(source_id, owner_ref, content, metadata, content_hash) "
                        "ON CONFLICT (kind, source_id) DO UPDATE SET owner_ref = EXCLUDED.owner_ref, "
                        "content = EXCLUDED.content, metadata = EXCLUDED.metadata, "
                        "content_hash = EXCLUDED.content_hash, tsv = EXCLUDED.tsv, updated_at = CURRENT_TIMESTAMP "
                        "RETURNING id, source_id"
                    ),
                    params,
                )
                ids.update({row.source_id: row.id for row in result})
        return ids

    def known_hashes(self, kind: str, source_ids: Sequence[str]) -> dict[str, str]:
        if not source_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT source_id, content_hash FROM search_documents "
                    "WHERE kind = :kind AND source_id = ANY(:source_ids)"
                ),
                {"kind": kind, "source_ids": list(source_ids)},
            )
            return {row.source_id: row.content_hash for row in rows}

    def delete_documents(self, kind: str, source_ids: Sequence[str]) -> int:
        deleted = 0
        with self._engine.begin() as conn:
            for batch in _batches(list(source_ids)):
                deleted += conn.execute(
                    sa.text("DELETE FROM search_documents WHERE kind = :kind AND source_id = ANY(:source_ids)"),
                    {"kind": kind, "source_ids": list(batch)},
                ).rowcount
        return deleted

    def set_vectors(
        self, model: str, rows: Sequence[tuple[int, Sequence[float]]], expected_hashes: Mapping[int, str] | None = None
    ) -> int:
        written = 0
        with self._engine.begin() as conn:
            for batch in _batches(list(rows)):
                if expected_hashes is None:
                    conn.execute(
                        sa.text(
                            "INSERT INTO search_vectors (doc_id, model, embedding) "
                            "VALUES (:doc_id, :model, :embedding) "
                            "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding"
                        ),
                        [
                            {"doc_id": doc_id, "model": model, "embedding": [float(x) for x in vec]}
                            for doc_id, vec in batch
                        ],
                    )
                    written += len(batch)
                    continue
                for doc_id, vec in batch:
                    written += conn.execute(
                        sa.text(
                            "INSERT INTO search_vectors (doc_id, model, embedding) "
                            "SELECT d.id, :model, :embedding FROM search_documents d "
                            "WHERE d.id = :doc_id AND d.content_hash = :hash "
                            "ON CONFLICT (doc_id, model) DO UPDATE SET embedding = EXCLUDED.embedding"
                        ),
                        {
                            "doc_id": doc_id,
                            "model": model,
                            "embedding": [float(x) for x in vec],
                            "hash": expected_hashes.get(doc_id, ""),
                        },
                    ).rowcount
        return written

    def stored_models(self) -> set[str]:
        with self._engine.connect() as conn:
            return set(conn.execute(sa.text("SELECT DISTINCT model FROM search_vectors")).scalars())

    def has_missing_embeddings(self, model: str) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT EXISTS (SELECT 1 FROM search_documents d WHERE NOT EXISTS "
                        "(SELECT 1 FROM search_vectors v WHERE v.doc_id = d.id AND v.model = :model))"
                    ),
                    {"model": model},
                ).scalar()
            )

    def documents_missing(self, model: str, limit: int, after_id: int = 0) -> list[tuple[int, str, str]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT d.id, d.content, d.content_hash FROM search_documents d WHERE d.id > :after AND NOT EXISTS "
                    "(SELECT 1 FROM search_vectors v WHERE v.doc_id = d.id AND v.model = :model) "
                    "ORDER BY d.id LIMIT :limit"
                ),
                {"model": model, "limit": int(limit), "after": int(after_id)},
            )
            return [(row.id, row.content, row.content_hash) for row in rows]

    def delete_other_models(self, keep: Sequence[str]) -> int:
        with self._engine.begin() as conn:
            return conn.execute(
                sa.text("DELETE FROM search_vectors WHERE NOT (model = ANY(:keep))"), {"keep": list(keep)}
            ).rowcount

    def word_candidates(
        self, query: str, scope: DocumentScope, limit: int, kinds: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        if scope.reaches_nothing or not query.strip():
            return []
        readable = scope.readable_documents("d")
        kind_filter = " AND d.kind = ANY(:kinds)" if kinds else ""
        stmt = sa.text(
            f"SELECT {_DOC_COLUMNS}, ts_rank_cd(d.tsv, q.query) AS score "
            f"FROM {readable.text}, (SELECT plainto_tsquery('simple', :q) AS query) q "
            f"WHERE d.tsv @@ q.query{kind_filter} ORDER BY score DESC, d.id LIMIT :limit"
        )
        params = {**readable.params, "q": query, "limit": int(limit)}
        if kinds:
            params["kinds"] = list(kinds)
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(stmt, params).mappings()]

    def vector_candidates(
        self,
        model: str,
        query_vector: Sequence[float],
        scope: DocumentScope,
        limit: int,
        kinds: Sequence[str] | None = None,
        scan_cap: int = VECTOR_SCAN_CAP,
    ) -> list[dict[str, Any]]:
        if scope.reaches_nothing:
            return []
        readable = scope.readable_documents("d")
        kind_filter = " WHERE d.kind = ANY(:kinds)" if kinds else ""
        stmt = sa.text(
            f"SELECT {_DOC_COLUMNS}, v.embedding FROM {readable.text} "
            f"JOIN search_vectors v ON v.doc_id = d.id AND v.model = :model{kind_filter} "
            "ORDER BY d.id LIMIT :cap"
        )
        params = {**readable.params, "model": model, "cap": int(scan_cap)}
        if kinds:
            params["kinds"] = list(kinds)
        with self._engine.connect() as conn:
            rows = [dict(row) for row in conn.execute(stmt, params).mappings()]
        if not rows:
            return []
        matrix = np.asarray([row.pop("embedding") for row in rows], dtype=np.float32)
        query = np.asarray(query_vector, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query) or 1.0)
        scores = (matrix @ query) / np.where(norms == 0, 1.0, norms)
        order = np.argsort(-scores, kind="stable")[: int(limit)]
        return [{**rows[i], "score": float(scores[i])} for i in order]
