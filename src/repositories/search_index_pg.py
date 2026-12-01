from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import numpy as np
import sqlalchemy as sa
from sqlalchemy import Engine

from src.search.index_scope import DocumentScope

logger = logging.getLogger(__name__)

BATCH = 500
VECTOR_SCAN_CAP = 50000
HNSW_MAX_DIMENSIONS = 4000
HNSW_EF_SEARCH_MAX = 1000
_HNSW_BUILD_LOCK = "hashtext('search_vectors:hnsw')"
_HNSW_PREFIX = "ix_search_vectors_hnsw_"
_MODEL_LITERAL = re.compile(r"[A-Za-z0-9._:/|@+=-]{1,200}")
_INDEX_DIMENSIONS = re.compile(r"halfvec\((\d+)\)")

_DOC_COLUMNS = "d.id, d.kind, d.source_id, d.owner_ref, d.content, d.metadata"


def indexable_model(model: str) -> bool:
    return bool(_MODEL_LITERAL.fullmatch(model))


def hnsw_index_name(model: str) -> str:
    return _HNSW_PREFIX + hashlib.sha1(model.encode()).hexdigest()[:16]


def _vector_literal(values: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in values) + "]"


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

    def documents_missing(
        self, model: str, limit: int, after_id: int = 0, kinds: Sequence[str] | None = None
    ) -> list[tuple[int, str, str]]:
        kind_filter = " AND d.kind = ANY(:kinds)" if kinds else ""
        params: dict[str, Any] = {"model": model, "limit": int(limit), "after": int(after_id)}
        if kinds:
            params["kinds"] = list(kinds)
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    f"SELECT d.id, d.content, d.content_hash FROM search_documents d WHERE d.id > :after{kind_filter} "
                    "AND NOT EXISTS (SELECT 1 FROM search_vectors v WHERE v.doc_id = d.id AND v.model = :model) "
                    "ORDER BY d.id LIMIT :limit"
                ),
                params,
            )
            return [(row.id, row.content, row.content_hash) for row in rows]

    def kind_hashes(self, kind: str) -> dict[str, str]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT source_id, content_hash FROM search_documents WHERE kind = :kind"), {"kind": kind}
            )
            return {row.source_id: row.content_hash for row in rows}

    def kind_vectors(self, model: str, kind: str, source_ids: Sequence[str]) -> dict[str, list[float]]:
        if not source_ids:
            return {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT d.source_id, v.embedding FROM search_documents d "
                    "JOIN search_vectors v ON v.doc_id = d.id AND v.model = :model "
                    "WHERE d.kind = :kind AND d.source_id = ANY(:ids)"
                ),
                {"model": model, "kind": kind, "ids": list(source_ids)},
            )
            return {row.source_id: list(row.embedding) for row in rows}

    def delete_other_models(self, keep: Sequence[str]) -> int:
        with self._engine.begin() as conn:
            deleted = conn.execute(
                sa.text("DELETE FROM search_vectors WHERE NOT (model = ANY(:keep))"), {"keep": list(keep)}
            ).rowcount
        try:
            self._drop_indexes_except({hnsw_index_name(model) for model in keep})
        except sa.exc.DBAPIError:
            logger.warning("search_vectors: dropping the index of a retired model failed", exc_info=True)
        return deleted

    def _drop_indexes_except(self, keep: set[str]) -> None:
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            names = conn.execute(
                sa.text("SELECT indexname FROM pg_indexes WHERE tablename = 'search_vectors' AND indexname LIKE :p"),
                {"p": _HNSW_PREFIX + "%"},
            ).scalars()
            for name in [n for n in names if n not in keep]:
                conn.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))

    def model_dimensions(self, model: str) -> int | None:
        with self._engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT array_length(embedding, 1) FROM search_vectors WHERE model = :model LIMIT 1"),
                {"model": model},
            ).scalar()

    def _index_state(self, conn: sa.Connection, model: str) -> tuple[bool, int | None] | None:
        row = conn.execute(
            sa.text(
                "SELECT i.indisvalid, pg_get_indexdef(i.indexrelid) FROM pg_index i "
                "WHERE i.indexrelid = to_regclass(:name)"
            ),
            {"name": hnsw_index_name(model)},
        ).first()
        if row is None:
            return None
        found = _INDEX_DIMENSIONS.search(row[1])
        return bool(row[0]), int(found.group(1)) if found else None

    def vector_index_dimensions(self, model: str) -> int | None:
        with self._engine.connect() as conn:
            state = self._index_state(conn, model)
        return state[1] if state and state[0] else None

    def _vector_extension_ready(self) -> bool:
        with self._engine.connect() as conn:
            if conn.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).first():
                return True
            if not conn.execute(sa.text("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")).first():
                return False
        try:
            with self._engine.begin() as conn:
                conn.execute(sa.text("CREATE EXTENSION IF NOT EXISTS vector"))
        except sa.exc.DBAPIError:
            logger.warning("search_vectors: the vector extension is available but could not be created", exc_info=True)
            return False
        return True

    def ensure_vector_index(self, model: str) -> bool:
        if not _MODEL_LITERAL.fullmatch(model):
            return False
        dims = self.model_dimensions(model)
        if not dims or dims > HNSW_MAX_DIMENSIONS or not self._vector_extension_ready():
            return False
        name = hnsw_index_name(model)
        with self._engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            if not conn.execute(sa.text(f"SELECT pg_try_advisory_lock({_HNSW_BUILD_LOCK})")).scalar():
                return False
            try:
                state = self._index_state(conn, model)
                if state is not None and state[0] and state[1] == dims:
                    return True
                if state is not None:
                    conn.execute(sa.text(f"DROP INDEX CONCURRENTLY IF EXISTS {name}"))
                conn.execute(
                    sa.text(
                        f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON search_vectors "
                        f"USING hnsw ((embedding::halfvec({dims})) halfvec_cosine_ops) WHERE model = '{model}'"
                    )
                )
                state = self._index_state(conn, model)
                return state is not None and state[0]
            except sa.exc.DBAPIError:
                logger.warning("search_vectors: building the index for %s failed", model, exc_info=True)
                return False
            finally:
                conn.execute(sa.text(f"SELECT pg_advisory_unlock({_HNSW_BUILD_LOCK})"))

    def ensure_vector_indexes(self, min_rows: int = VECTOR_SCAN_CAP) -> list[str]:
        with self._engine.connect() as conn:
            large = conn.execute(
                sa.text("SELECT model FROM search_vectors GROUP BY model HAVING count(*) > :n ORDER BY model"),
                {"n": int(min_rows)},
            ).scalars()
            models = list(large)
        return [model for model in models if self.ensure_vector_index(model)]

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
        indexed = self.vector_index_dimensions(model) if _MODEL_LITERAL.fullmatch(model) else None
        found: list[dict[str, Any]] = []
        if indexed is not None and indexed == len(query_vector):
            found = self._indexed_candidates(model, query_vector, readable, limit, kinds)
            if len(found) >= int(limit):
                return found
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
            seen = {row["id"] for row in rows}
            extra = [row["id"] for row in found if row["id"] not in seen]
            if extra:
                rows += [
                    dict(row)
                    for row in conn.execute(
                        sa.text(
                            f"SELECT {_DOC_COLUMNS}, v.embedding FROM {readable.text} "
                            f"JOIN search_vectors v ON v.doc_id = d.id AND v.model = :model{kind_filter or ' WHERE TRUE'}"
                            " AND d.id = ANY(:extra)"
                        ),
                        {**params, "extra": extra},
                    ).mappings()
                ]
        if not rows:
            return []
        rows.sort(key=lambda row: row["id"])
        matrix = np.asarray([row.pop("embedding") for row in rows], dtype=np.float32)
        query = np.asarray(query_vector, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1) * (np.linalg.norm(query) or 1.0)
        scores = (matrix @ query) / np.where(norms == 0, 1.0, norms)
        order = np.argsort(-scores, kind="stable")[: int(limit)]
        return [{**rows[i], "score": float(scores[i])} for i in order]

    @staticmethod
    def _indexed_statement(
        model: str, dims: int, readable: Any, limit: int, kinds: Sequence[str] | None, query_vector: Sequence[float]
    ) -> tuple[sa.TextClause, dict[str, Any]]:
        kind_filter = " AND d.kind = ANY(:kinds)" if kinds else ""
        distance = f"v.embedding::halfvec({dims}) <=> CAST(:q AS halfvec({dims}))"
        stmt = sa.text(
            f"SELECT * FROM (SELECT {_DOC_COLUMNS}, 1 - ({distance}) AS score FROM search_vectors v "
            f"JOIN {readable.text} ON d.id = v.doc_id WHERE v.model = '{model}'{kind_filter} "
            f"ORDER BY {distance} LIMIT :limit) ranked ORDER BY score DESC, id"
        )
        params = {**readable.params, "q": _vector_literal(query_vector), "limit": int(limit)}
        if kinds:
            params["kinds"] = list(kinds)
        return stmt, params

    def _indexed_candidates(
        self, model: str, query_vector: Sequence[float], readable: Any, limit: int, kinds: Sequence[str] | None
    ) -> list[dict[str, Any]]:
        stmt, params = self._indexed_statement(model, len(query_vector), readable, limit, kinds, query_vector)
        with self._engine.begin() as conn:
            conn.execute(
                sa.text("SELECT set_config('hnsw.ef_search', :ef, true)"),
                {"ef": str(min(max(100, 4 * int(limit)), HNSW_EF_SEARCH_MAX))},
            )
            version = conn.execute(sa.text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar()
            if version and tuple(int(x) for x in re.findall(r"\d+", version)[:2]) >= (0, 8):
                conn.execute(sa.text("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)"))
            return [dict(row) for row in conn.execute(stmt, params).mappings()]
