"""Postgres-backed repository for ``corpus_chunks`` (v82).

Mirrors ``src/repositories/corpus_chunks.py`` (the DuckDB impl) on the
``CorpusChunksRepository`` public surface. Cross-engine parity is covered
by ``tests/db_pg/test_corpus_chunks_contract.py``.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from sqlalchemy.engine import Engine

from src.ingest.embeddings import (
    BUILTIN_MODELS,
    BUILTIN_TAGGED,
    ENDPOINT_TAGGED,
    LEGACY_BUILTIN,
    UNTAGGED,
    VECTOR_SAMPLE_ROWS,
    embedding_dimension,
    is_endpoint_key,
    key_dimension,
    search_vector_key,
    serving_model_key,
)
from src.db_pg import exceeded_statement_bound
from src.search.chunk_ids import chunk_ids
from src.search.chunk_window import CHUNK_WINDOW_SQL
from src.search import collection_mirror
from src.search.index_mirror import mirror_safely
from src.search.vector_columns import ENDPOINT_TAG, column_counts
from src.search.words import words

if TYPE_CHECKING:
    from src.search.scope import RetrievalScope
    from src.sharepoint_access.scope import ReadScope

# Column-pruned SELECT list for the retrieval candidate-set fetch (#2151) —
# mirrors src/repositories/corpus_chunks.py's ``_SELECT_NO_EMBED``. Never
# selects ``embedding``; ``list_embeddings_for_ids`` is the only path that
# fetches vectors, and only for a caller-bounded id set.
_TEXT_SHA256 = "encode(sha256(convert_to(text, 'UTF8')), 'hex')"
_SELECT_NO_EMBED = "id, corpus_id, file_id, ordinal, text, section_path, page, bbox, metadata, created_at"
# Qualified variant for the ``search_by_filename`` JOIN, where ``corpus_files``
# also has ``id``/``corpus_id``/``created_at`` columns.
_SELECT_CC_NO_EMBED = ", ".join(f"cc.{c}" for c in _SELECT_NO_EMBED.split(", "))

_STATEMENT_TIMEOUT_MS = 5_000
_RETIRE_TIMEOUT_MS = 30_000
_HAS_SIDE_VECTOR = "SELECT EXISTS (SELECT 1 FROM corpus_chunk_vectors WHERE model = :model)"
_HAS_TEXT = "c.text IS NOT NULL AND c.text <> ''"
_NO_SIDE_VECTOR = "NOT EXISTS (SELECT 1 FROM corpus_chunk_vectors v WHERE v.chunk_id = c.id AND v.model = :model)"
_ALL_TERMS_TIMEOUT_MS = 35_000
_ANY_TERM_TIMEOUT_MS = 10_000

# Ranking cap for ``search_candidates`` (P1 perf fix, 2026-09 — see that
# method's docstring for the live finding). A plain multiplier + floor, not
# a config knob (project rule: defaults live in code, not a speculative new
# setting) — the candidate set fed to ``ts_rank_cd`` is capped at
# ``max(limit * _RANK_CANDIDATE_MULTIPLIER, _RANK_CANDIDATE_FLOOR)`` rows
# regardless of how many rows match the ``tsquery``.
_RANK_CANDIDATE_MULTIPLIER = 4
_RANK_CANDIDATE_FLOOR = 20_000

# The tokenizer config shared by everything full-text on this table: the
# ``0101`` GIN index expression, the WHERE predicate in ``search_candidates``,
# the stored ``tsv`` column ``add_many`` writes (migration
# ``0114_corpus_chunks_tsv``) and the per-row fallback that stands in for it.
# A vector built with any other config would rank differently from the
# expression it replaces, so this is one literal, used everywhere.
_FTS_CONFIG = "simple"

# How many DISTINCT query terms the any-term top-up pass (see
# ``search_candidates``) will fan out over — one bounded index scan each, so
# a pathologically long question must not turn into a pathologically wide
# UNION. Deliberately well below the sibling term bounds (16, in this
# module's DuckDB twin and in ``retrieval._MAX_FILENAME_TERMS``): the cost
# here is per-term SCANS rather than per-term WHERE clauses, and the GIN
# index that makes each one cheap may be absent on a given instance (see
# ``search_candidates``).
#
# Trade-off, stated rather than hidden: terms past the 8th get no window of
# their own, in first-seen order — so on a question long enough to reach
# this bound, a discriminating term late in the sentence depends on the
# ALL-terms pass to surface its chunks. Not reordered by any rarity
# heuristic on purpose: the only stopword vocabulary in this codebase lives
# in ``src.ingest.retrieval``, which imports THIS module, and a hand-copied
# second list is the kind of duplication that drifts silently.
_MAX_FTS_TERMS = 8
_ANY_TERM_POOL = 64


logger = logging.getLogger(__name__)


class PartialCandidates(list):
    partial = True


def _without_stop_words(terms: list[str]) -> list[str]:
    from src.ingest.retrieval import _QUERY_STOP_TOKENS

    return [t for t in terms if t not in _QUERY_STOP_TOKENS]


def _any_term_cap() -> int:
    from app.instance_config import get_value

    try:
        return max(1, int(get_value("collections", "search_any_term_max_terms", default=_MAX_FTS_TERMS)))
    except (TypeError, ValueError):
        return _MAX_FTS_TERMS


def _longest_terms(terms: list[str], cap: int) -> list[str]:
    if len(terms) <= cap:
        return terms
    kept = sorted(sorted(range(len(terms)), key=lambda i: -len(terms[i]))[:cap])
    return [terms[i] for i in kept]


def _fts_terms(query: str, limit: int = _MAX_FTS_TERMS) -> list[str]:
    """Distinct word tokens of ``query``, order-preserving, bounded."""
    seen: set[str] = set()
    out: list[str] = []
    for tok in words(query):
        if tok not in seen:
            seen.add(tok)
            out.append(tok)
        if len(out) >= limit:
            break
    return out


class CorpusChunksPgRepository:
    """Postgres twin of ``CorpusChunksRepository``."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def add_many(self, chunks: list[dict[str, Any]]) -> int:
        """Bulk-insert chunk rows.

        Each dict must contain ``corpus_id``, ``file_id``, ``ordinal``,
        ``text``.  Optional keys: ``embedding`` (list of 384 floats, else NULL),
        ``section_path``, ``page``, ``bbox``, ``metadata``.

        The PG ``embedding`` column is an unbounded ``real[]`` (float4, matching
        the DuckDB ``FLOAT[384]`` storage precision; pgvector is a later option),
        so the dimension is not enforced by the column type on either backend.
        Both repos therefore validate explicitly, up front in a pre-loop pass —
        so a wrong-dimension vector raises the same ``ValueError`` before any
        insert round-trip, mirroring the DuckDB sibling.

        Also writes ``tsv`` — the tokenized body,
        ``to_tsvector('simple', text)`` — from the insert itself (migration
        ``0114_corpus_chunks_tsv``), so a new row is rankable from its
        stored vector without any backfill; see ``search_candidates`` for
        why ranking reads that column and how a row without one (written
        before the column existed, not yet backfilled) still ranks. The
        DuckDB sibling has no such column (frozen backend, no ranking).

        Pass all chunks of a file in one call: a chunk's id counts the repeats
        of its text within the call (:func:`chunk_ids`).

        Returns the number of rows inserted.
        """
        if not chunks:
            return 0
        dim = embedding_dimension()
        for chunk in chunks:
            embedding = chunk.get("embedding")
            if embedding is not None and len(embedding) != dim:
                raise ValueError(f"embedding must be {dim}-dim, got {len(embedding)}")
        added = chunk_ids(chunks)
        with self._engine.begin() as conn:
            for chunk_id, chunk in zip(added, chunks):
                embedding = chunk.get("embedding")
                conn.execute(
                    sa.text(
                        "INSERT INTO corpus_chunks "
                        "(id, corpus_id, file_id, ordinal, text, tsv, embedding, embedding_model, "
                        " section_path, page, bbox, metadata) "
                        "VALUES (:id, :corpus_id, :file_id, :ordinal, :text, "
                        f"        to_tsvector('{_FTS_CONFIG}', :tsv_text), :embedding, :embedding_model, "
                        "        :section_path, :page, :bbox, :metadata) "
                        "ON CONFLICT (id) DO UPDATE SET corpus_id = EXCLUDED.corpus_id, ordinal = EXCLUDED.ordinal, "
                        "page = EXCLUDED.page, bbox = EXCLUDED.bbox, metadata = EXCLUDED.metadata, "
                        "embedding = COALESCE(EXCLUDED.embedding, corpus_chunks.embedding), "
                        "embedding_model = CASE WHEN EXCLUDED.embedding IS NULL "
                        "THEN corpus_chunks.embedding_model ELSE EXCLUDED.embedding_model END, "
                        "created_at = CURRENT_TIMESTAMP"
                    ),
                    {
                        "id": chunk_id,
                        "corpus_id": chunk["corpus_id"],
                        "file_id": chunk["file_id"],
                        "ordinal": chunk.get("ordinal"),
                        "text": chunk.get("text"),
                        # The same value bound twice under two names on purpose:
                        # psycopg deduces one parameter's type from every place
                        # it appears, and the varchar column vs. to_tsvector's
                        # text argument disagree ("inconsistent types deduced").
                        "tsv_text": chunk.get("text"),
                        "embedding": embedding,
                        "embedding_model": chunk.get("embedding_model") if embedding is not None else None,
                        "section_path": chunk.get("section_path"),
                        "page": chunk.get("page"),
                        "bbox": chunk.get("bbox"),
                        "metadata": chunk.get("metadata"),
                    },
                )
            mirror_safely(conn, "the collection chunks", lambda: collection_mirror.sync_chunks(conn, added))
        return len(chunks)

    def clear_stale_vectors(self, file_id: str, model: str) -> None:
        with self._engine.begin() as conn:
            cleared = list(
                conn.execute(
                    sa.text(
                        "UPDATE corpus_chunks SET embedding = NULL, embedding_model = NULL "
                        "WHERE file_id = :file_id AND embedding_model = :model RETURNING id"
                    ),
                    {"file_id": file_id, "model": model},
                ).scalars()
            )
            mirror_safely(conn, "the collection chunks", lambda: collection_mirror.sync_chunk_vectors(conn, cleared))

    def reusable_vectors(self, file_id: str, model: str) -> dict[str, list[float]]:
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(
                    "SELECT text_sha256, embedding FROM corpus_chunk_reuse WHERE file_id = :file_id AND model = :model "
                    "UNION ALL "
                    f"SELECT {_TEXT_SHA256}, embedding FROM corpus_chunks "
                    "WHERE file_id = :file_id AND embedding_model = :model AND embedding IS NOT NULL "
                    "AND text IS NOT NULL"
                ),
                {"file_id": file_id, "model": model},
            ).all()
        return {digest: list(vector) for digest, vector in rows}

    def park_vectors(self, file_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(
                sa.text(
                    "INSERT INTO corpus_chunk_reuse (file_id, text_sha256, model, embedding) "
                    f"SELECT file_id, {_TEXT_SHA256}, embedding_model, embedding FROM corpus_chunks "
                    "WHERE file_id = :file_id AND embedding_model IS NOT NULL AND embedding IS NOT NULL "
                    "AND text IS NOT NULL ON CONFLICT DO NOTHING"
                ),
                {"file_id": file_id},
            )

    def clear_parked_vectors(self, file_id: str) -> None:
        with self._engine.begin() as conn:
            conn.execute(sa.text("DELETE FROM corpus_chunk_reuse WHERE file_id = :file_id"), {"file_id": file_id})

    def delete_for_file(self, file_id: str) -> None:
        """Remove all chunks for the given file (idempotent)."""
        with self._engine.begin() as conn:
            removed = list(
                conn.execute(
                    sa.text("DELETE FROM corpus_chunks WHERE file_id = :file_id RETURNING id"),
                    {"file_id": file_id},
                ).scalars()
            )
            mirror_safely(
                conn, "the collection chunks", lambda: collection_mirror.delete_chunks(conn, removed), removal=True
            )

    def reassign_file_corpus(
        self, file_id: str, target_corpus_id: str, *, expected_corpus_id: str | None = None
    ) -> int:
        """Repoint one file's chunks at the collection it now lives in; return
        the count. See the DuckDB twin for why the column must follow the file,
        and what ``expected_corpus_id`` (a compare-and-set) is for.
        """
        sql = "UPDATE corpus_chunks SET corpus_id = :target WHERE file_id = :file_id"
        params: dict[str, Any] = {"target": target_corpus_id, "file_id": file_id}
        if expected_corpus_id is not None:
            sql += " AND corpus_id = :expected"
            params["expected"] = expected_corpus_id
        with self._engine.begin() as conn:
            moved = list(conn.execute(sa.text(sql + " RETURNING id"), params).scalars())
            mirror_safely(
                conn,
                "the collection chunks",
                lambda: collection_mirror.move_chunks(conn, moved, target_corpus_id),
                removal=True,
            )
            return len(moved)

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def list_for_file(self, file_id: str) -> list[dict[str, Any]]:
        """All chunks for one file, ordered by ordinal."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, corpus_id, file_id, ordinal, text, embedding, "
                        "       section_path, page, bbox, metadata, created_at "
                        "FROM corpus_chunks WHERE file_id = :file_id ORDER BY ordinal"
                    ),
                    {"file_id": file_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def chunk_window(
        self, scope: ReadScope, corpus_id: str, file_id: str, revision: str, chunk_id: str
    ) -> list[dict[str, Any]]:
        files = scope.readable_files("f")
        chunks = scope.readable_chunks("c")
        sql = sa.text(CHUNK_WINDOW_SQL.format(bind=":", files=files.text, chunks=chunks.text))
        params = {"corpus_id": corpus_id, "file_id": file_id, "revision": revision, "chunk_id": chunk_id}
        with self._engine.connect() as conn:
            return [dict(row) for row in conn.execute(sql, {**files.params, **chunks.params, **params}).mappings()]

    def list_text_for_file(self, file_id: str, limit: int | None = None) -> list[str]:
        """Chunk texts for one file in ordinal order — nothing else.

        The whole-file text a preview pages over needs only this column;
        ``list_for_file`` also hauls every chunk's embedding out of the
        database, which a preview never reads.
        """
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT text FROM corpus_chunks WHERE file_id = :file_id ORDER BY ordinal LIMIT :limit"),
                {"file_id": file_id, "limit": limit},
            ).all()
        return [r[0] for r in rows]

    def file_ids_with_text(self, scope: ReadScope, file_ids: list[str]) -> set[str]:
        if not file_ids:
            return set()
        readable = scope.readable_chunks("rc")
        sql = f"SELECT DISTINCT rc.file_id FROM {readable.text} WHERE rc.file_id IN :ids AND rc.text ~ '[^[:space:]]'"
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text(sql).bindparams(sa.bindparam("ids", expanding=True)),
                {**readable.params, "ids": list(file_ids)},
            ).all()
        return {r[0] for r in rows}

    def list_for_corpus(self, corpus_id: str) -> list[dict[str, Any]]:
        """All chunks for an entire corpus, ordered by file_id then ordinal."""
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT id, corpus_id, file_id, ordinal, text, embedding, "
                        "       section_path, page, bbox, metadata, created_at "
                        "FROM corpus_chunks WHERE corpus_id = :corpus_id "
                        "ORDER BY file_id, ordinal"
                    ),
                    {"corpus_id": corpus_id},
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_for_corpus_batch(
        self,
        corpus_id: str,
        *,
        after_id: str | None = None,
        limit: int,
        outside_sharepoint_only: bool = False,
    ) -> list[dict[str, Any]]:
        """One bounded, keyset-paginated page of a corpus's chunks, ordered
        by ``id`` ascending — the PG twin of
        ``CorpusChunksRepository.list_for_corpus_batch``. See that
        docstring for the full contract (keyset pagination via
        ``after_id``, the memory-bound rationale, TCRD-296 synthesis C.15).
        """
        where = "c.corpus_id = :corpus_id"
        params: dict[str, Any] = {"corpus_id": corpus_id, "limit": limit}
        if outside_sharepoint_only:
            where += " AND c.file_id IN (SELECT id FROM corpus_files WHERE corpus_id = :corpus_id AND sp_origin <> 'sharepoint')"
        if after_id is not None:
            where += " AND c.id > :after_id"
            params["after_id"] = after_id
        model = search_vector_key()
        vector, join = "c.embedding", ""
        if model is not None:
            counts, count_params = column_counts(model, "c")
            vector = f"COALESCE(v.embedding, CASE WHEN {counts} THEN c.embedding END)"
            join = " LEFT JOIN corpus_chunk_vectors v ON v.chunk_id = c.id AND v.model = :model"
            params.update({"model": model, **count_params})
        with self._engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT c.id, c.corpus_id, c.file_id, c.ordinal, c.text, "
                        f"{vector} AS embedding, c.section_path, c.page, c.bbox, c.metadata, c.created_at "
                        f"FROM corpus_chunks c{join} WHERE {where} "
                        "ORDER BY c.id LIMIT :limit"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
        return [dict(r) for r in rows]

    def list_for_corpora(
        self,
        scope: RetrievalScope,
        *,
        query_terms: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Candidate chunks across several corpora, for retrieval (#2151).

        Mirrors ``src/repositories/corpus_chunks.py``'s DuckDB sibling —
        see its docstring for the column-pruning / prefilter / limit
        contract. ``SET LOCAL statement_timeout`` guards the query the same
        way ``src/repositories/graph_pg.py``'s ILIKE-driven candidate scans
        are guarded (an unbounded prefilter scan must not stall a pooled
        connection). DuckDB has no equivalent per-statement wall-clock
        timeout primitive, so that guard is PG-only; the row cap (``limit``)
        is the shared, cross-backend bound both repos apply.
        """
        readable = scope.readable_chunks("rc")
        params: dict[str, Any] = dict(readable.params)
        where_extra = ""
        if query_terms:
            term_clauses = []
            for i, term in enumerate(query_terms):
                key = f"term_{i}"
                term_clauses.append(f"text ILIKE :{key}")
                params[key] = f"%{term}%"
            where_extra = " WHERE (" + " OR ".join(term_clauses) + ")"
        limit_sql = ""
        if limit is not None:
            params["limit_n"] = int(limit)
            limit_sql = " LIMIT :limit_n"
        sql = sa.text(
            f"SELECT {_SELECT_NO_EMBED} FROM {readable.text}{where_extra} ORDER BY file_id, ordinal{limit_sql}"
        )
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            rows = conn.execute(sql, params).mappings().all()
        out = []
        for r in rows:
            d = dict(r)
            d["embedding"] = None
            out.append(d)
        return out

    def count_for_corpora(self, scope: RetrievalScope) -> int:
        """Cheap ``COUNT(*)`` over the chunks the scope can read (#2151). On
        the search path this is consulted only when a stopword-only query
        filled the candidate cap (the ``SearchQueryTooBroad`` message carries
        it) — never on an ordinary search."""
        readable = scope.readable_chunks("rc")
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            scope.tune_search_connection(conn)
            row = conn.execute(sa.text(f"SELECT COUNT(*) FROM {readable.text}"), readable.params).first()
        return int(row[0]) if row else 0

    def count_for_corpus(
        self, corpus_id: str, *, limit: int | None = None, outside_sharepoint_only: bool = False
    ) -> int:
        """Unscoped chunk count of one corpus, for the packaging job."""
        where = "corpus_id = :corpus_id"
        params: dict[str, Any] = {"corpus_id": corpus_id}
        if outside_sharepoint_only:
            where += " AND file_id IN (SELECT id FROM corpus_files WHERE corpus_id = :corpus_id AND sp_origin <> 'sharepoint')"
        query = f"SELECT COUNT(*) FROM corpus_chunks WHERE {where}"
        if limit is not None:
            query = f"SELECT COUNT(*) FROM (SELECT 1 FROM corpus_chunks WHERE {where} LIMIT :limit) AS bounded"
            params["limit"] = limit
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            row = conn.execute(sa.text(query), params).first()
        return int(row[0]) if row else 0

    def list_embeddings_for_ids(self, scope: RetrievalScope, ids: list[str]) -> dict[str, list[float]]:
        """``{chunk_id: embedding}`` for the given ids that HAVE a stored
        vector (#2151) — phase 2 of the retrieval layer's two-phase hybrid
        fetch. An id with no stored embedding (or that does not exist) is
        simply absent from the returned mapping, as is an id the scope cannot
        read. Empty ``ids`` → ``{}``."""
        if not ids:
            return {}
        readable = scope.readable_chunks("rc")
        model = search_vector_key()
        joins = ""
        embedding = "rc.embedding"
        params: dict[str, Any] = {}
        if model is not None:
            counts, count_params = column_counts(model, "rc")
            joins = " LEFT JOIN corpus_chunk_vectors v ON v.chunk_id = rc.id AND v.model = :model"
            embedding = f"COALESCE(v.embedding, CASE WHEN {counts} THEN rc.embedding END)"
            params = {"model": model, **count_params}
        fingerprint = collection_mirror.serving_fingerprint()
        if fingerprint is not None:
            joins += (
                f" LEFT JOIN search_documents sd ON sd.kind = '{collection_mirror.KIND}' AND sd.source_id = rc.id"
                " AND sd.content = COALESCE(rc.text, '')"
                " LEFT JOIN search_vectors sv ON sv.doc_id = sd.id AND sv.model = :fingerprint"
            )
            embedding = f"COALESCE(sv.embedding, {embedding})"
            params["fingerprint"] = fingerprint
        sql = f"SELECT rc.id, {embedding} FROM {readable.text}{joins} WHERE rc.id IN :ids"
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            rows = conn.execute(
                sa.text(sql).bindparams(sa.bindparam("ids", expanding=True)),
                {**readable.params, **params, "ids": list(ids)},
            ).all()
        return {r[0]: list(r[1]) for r in rows if r[1] is not None}

    def list_missing_embeddings(
        self, *, after_id: str | None, limit: int, model: str | None = None
    ) -> list[dict[str, Any]]:
        clause, params = self._missing_filter(model)
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            rows = conn.execute(
                sa.text(
                    f"SELECT id, text FROM corpus_chunks c WHERE {clause} AND id > :after ORDER BY id LIMIT :limit"
                ),
                {"after": after_id or "", "limit": limit, **params},
            ).all()
        return [{"id": r[0], "text": r[1]} for r in rows]

    def has_missing_embeddings(self, model: str) -> bool:
        clause, params = self._missing_filter(model)
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            return bool(
                conn.execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM corpus_chunks c WHERE {clause})"), params).scalar()
            )

    def scan_missing_embeddings(
        self, *, after_id: str | None, window: int, model: str
    ) -> tuple[list[dict[str, Any]], str | None]:
        counts, params = column_counts(model, "c")
        params.update({"model": model, "after": after_id or ""})
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_RETIRE_TIMEOUT_MS}"))
            end = conn.execute(
                sa.text("SELECT id FROM corpus_chunks WHERE id > :after ORDER BY id OFFSET :skip LIMIT 1"),
                {"after": params["after"], "skip": int(window) - 1},
            ).scalar()
            upto = ""
            if end is not None:
                upto = " AND c.id <= :end"
                params["end"] = end
            rows = conn.execute(
                sa.text(
                    f"SELECT c.id, c.text FROM corpus_chunks c WHERE c.id > :after{upto} "
                    f"AND {_HAS_TEXT} AND NOT COALESCE({counts}, false) AND {_NO_SIDE_VECTOR} ORDER BY c.id"
                ),
                params,
            ).all()
        return [{"id": r[0], "text": r[1]} for r in rows], end

    def has_missing_embedding_index(self) -> bool:
        with self._engine.connect() as conn:
            return bool(
                conn.execute(
                    sa.text(
                        "SELECT indisvalid FROM pg_index "
                        "WHERE indexrelid = to_regclass('idx_corpus_chunks_missing_embedding')"
                    )
                ).scalar()
            )

    def sample_vector_shapes(self, rows: int) -> set[tuple[int, int]]:
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_RETIRE_TIMEOUT_MS}"))
            found = conn.execute(
                sa.text(
                    f"SELECT DISTINCT cardinality(embedding), CASE WHEN embedding_model IS NULL THEN {UNTAGGED} "
                    f"WHEN {ENDPOINT_TAG.format(column='embedding_model')} THEN {ENDPOINT_TAGGED} "
                    f"ELSE {BUILTIN_TAGGED} END FROM ("
                    "(SELECT embedding, embedding_model FROM corpus_chunks ORDER BY id LIMIT :rows) UNION ALL "
                    "(SELECT embedding, embedding_model FROM corpus_chunks ORDER BY id DESC LIMIT :rows)) edges "
                    "WHERE embedding IS NOT NULL"
                ),
                {"rows": int(rows)},
            ).all()
        return {(int(r[0]), int(r[1])) for r in found}

    def has_side_vectors(self, model: str) -> bool:
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_RETIRE_TIMEOUT_MS}"))
            return bool(conn.execute(sa.text(_HAS_SIDE_VECTOR), {"model": model}).scalar())

    def stored_models(self) -> set[str]:
        found: set[str] = set()
        in_column = {size for size, kind in self.sample_vector_shapes(VECTOR_SAMPLE_ROWS) if kind != ENDPOINT_TAGGED}
        legacy_first = sorted(BUILTIN_MODELS.items(), key=lambda item: item[0] != LEGACY_BUILTIN)
        with self._engine.begin() as conn:
            for key, (_, dim) in legacy_first:
                if LEGACY_BUILTIN in found:
                    break
                if dim in in_column or conn.execute(sa.text(_HAS_SIDE_VECTOR), {"model": key}).scalar():
                    found.add(key)
        return found

    def drop_retired_vectors(self, keep_model: str, limit: int) -> int:
        counts, count_params = column_counts(keep_model, "c")
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_RETIRE_TIMEOUT_MS}"))
            touched = list(
                conn.execute(
                    sa.text(
                        "DELETE FROM corpus_chunk_vectors WHERE ctid IN (SELECT o.ctid FROM corpus_chunk_vectors o "
                        f"WHERE o.model <> :model AND NOT {ENDPOINT_TAG.format(column='o.model')} "
                        "AND (EXISTS (SELECT 1 FROM corpus_chunk_vectors k "
                        "WHERE k.chunk_id = o.chunk_id AND k.model = :model) OR EXISTS (SELECT 1 FROM corpus_chunks c "
                        f"WHERE c.id = o.chunk_id AND {counts})) LIMIT :limit) "
                        "RETURNING chunk_id"
                    ),
                    {"model": keep_model, "limit": int(limit), **count_params},
                ).scalars()
            )
            removed = len(touched)
            if removed < limit:
                cleared = list(
                    conn.execute(
                        sa.text(
                            "UPDATE corpus_chunks SET embedding = NULL WHERE ctid IN (SELECT c.ctid FROM corpus_chunks c "
                            "WHERE c.embedding IS NOT NULL AND cardinality(c.embedding) <> :dim "
                            f"AND (c.embedding_model IS NULL OR NOT {ENDPOINT_TAG.format(column='c.embedding_model')}) "
                            "AND EXISTS (SELECT 1 FROM corpus_chunk_vectors v WHERE v.chunk_id = c.id AND v.model = :model) "
                            "LIMIT :limit) RETURNING id"
                        ),
                        {"model": keep_model, "limit": int(limit) - removed, **count_params},
                    ).scalars()
                )
                removed += len(cleared)
                touched += cleared
            mirror_safely(
                conn, "the collection chunks", lambda: collection_mirror.sync_chunk_vectors(conn, sorted(set(touched)))
            )
        return removed

    @classmethod
    def _missing_filter(cls, model: str | None) -> tuple[str, dict[str, Any]]:
        dim = embedding_dimension() if model is None else key_dimension(model)
        params: dict[str, Any] = {} if model is None else {"model": model}
        if model is None:
            clause = "(c.embedding IS NULL OR cardinality(c.embedding) <> :dim)"
            params["dim"] = dim
        elif not is_endpoint_key(model) and (dim != BUILTIN_MODELS[LEGACY_BUILTIN][1] or serving_model_key() != model):
            endpoint_tag = ENDPOINT_TAG.format(column="c.embedding_model")
            clause = f"(c.embedding IS NULL OR cardinality(c.embedding) <> :dim OR {endpoint_tag})"
            params["dim"] = dim
        else:
            clause = "c.embedding IS NULL"
        clause += f" AND {_HAS_TEXT}"
        if model is not None:
            clause += f" AND {_NO_SIDE_VECTOR}"
        return clause, params

    def set_missing_embeddings(self, vectors: dict[str, list[float]], model: str | None = None) -> int:
        dim = embedding_dimension() if model is None else key_dimension(model)
        for embedding in vectors.values():
            if len(embedding) != dim:
                raise ValueError(f"embedding must be {dim}-dim, got {len(embedding)}")
        endpoint = model is not None and is_endpoint_key(model)
        column = model is None or endpoint or serving_model_key() == model
        free = "embedding IS NULL" if model is not None else "(embedding IS NULL OR cardinality(embedding) <> :dim)"
        beside = ""
        beside_params: dict[str, Any] = {}
        if model is not None and column:
            counts, beside_params = column_counts(model, "c")
            beside = f" AND NOT COALESCE({counts}, false)"
        written: list[str] = []
        with self._engine.begin() as conn:
            for chunk_id, embedding in vectors.items():
                row = {"id": chunk_id, "embedding": list(embedding)}
                stored = 0
                if column:
                    stored = conn.execute(
                        sa.text(
                            "UPDATE corpus_chunks SET embedding = :embedding, embedding_model = :tag "
                            f"WHERE id = :id AND {free}"
                        ),
                        {**row, "tag": model if endpoint else None, **({"dim": dim} if model is None else {})},
                    ).rowcount
                if not stored and model is not None:
                    stored = conn.execute(
                        sa.text(
                            "INSERT INTO corpus_chunk_vectors (chunk_id, model, embedding) "
                            f"SELECT c.id, :model, :embedding FROM corpus_chunks c WHERE c.id = :id{beside} "
                            "ON CONFLICT (chunk_id, model) DO NOTHING"
                        ),
                        {**row, "model": model, **beside_params},
                    ).rowcount
                if stored:
                    written.append(chunk_id)
            mirror_safely(conn, "the collection chunks", lambda: collection_mirror.sync_chunk_vectors(conn, written))
        return len(written)

    def list_files_missing_pages(self, *, after_file_id: str | None, limit: int) -> list[str]:
        """File ids with at least one page-less chunk, ascending, keyset-paginated.

        Walks ``corpus_files`` by primary key and probes each file's chunks
        through the ``file_id`` index, stopping at the first page-less one,
        so the cost follows the files visited, not the chunk table's size.
        """
        with self._engine.begin() as conn:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_STATEMENT_TIMEOUT_MS}"))
            rows = conn.execute(
                sa.text(
                    "SELECT f.id FROM corpus_files f WHERE f.id > :after "
                    "AND EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.file_id = f.id AND c.page IS NULL) "
                    "ORDER BY f.id LIMIT :limit"
                ),
                {"after": after_file_id or "", "limit": limit},
            ).all()
        return [r[0] for r in rows]

    def list_chunk_pages(self, file_id: str) -> list[dict[str, Any]]:
        """One file's chunks as ``id``/``ordinal``/``text``/``page``, by ordinal — no embeddings."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                sa.text("SELECT id, ordinal, text, page FROM corpus_chunks WHERE file_id = :file_id ORDER BY ordinal"),
                {"file_id": file_id},
            ).all()
        return [{"id": r[0], "ordinal": r[1], "text": r[2], "page": r[3]} for r in rows]

    def set_missing_pages(self, pages: dict[str, int]) -> int:
        """Set ``page`` on chunks that have none; a chunk that already has one is left alone."""
        updated = 0
        with self._engine.begin() as conn:
            for chunk_id, page in pages.items():
                result = conn.execute(
                    sa.text("UPDATE corpus_chunks SET page = :page WHERE id = :id AND page IS NULL"),
                    {"id": chunk_id, "page": int(page)},
                )
                updated += result.rowcount or 0
        return updated

    def search_candidates(
        self,
        scope: RetrievalScope,
        query: str,
        *,
        limit: int,
        path_prefix: str | None = None,
        formats: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Bounded, server-ranked candidate set for retrieval (P0 OOM fix,
        2026-09).

        Live finding: an admin caller's ``GET /api/knowledge/search`` (also
        ``/api/collections/search`` and the MCP tools over the same
        function) resolved every collection it may access — on a
        production instance, ~390 SharePoint-derived collections — and
        ``list_for_corpora`` loaded EVERY chunk row across all of them
        before a single one was scored: a ~10M-row / 12GB table, a
        100+ second sequential scan, and ~10M materialized Python dicts
        that pushed uvicorn to 16.7GB RSS and got it OOM-killed (13 restarts
        in 75 minutes while users retried).

        This method pushes candidate SELECTION into SQL instead: Postgres
        full-text search (``to_tsvector('simple', text) @@
        plainto_tsquery('simple', :query)``), ranked by ``ts_rank_cd``,
        ``LIMIT :limit``. The process never holds more than ``limit`` rows
        in memory regardless of corpus size — the caller passes
        ``min(knowledge.retrieval.max_candidate_chunks,
        collections.search_max_chunks)`` (defaults 5000 / 25000; see
        ``src.ingest.retrieval.search_with_meta`` for how the two compose).
        Ranking WITHIN the candidate set (IDF-lexical + cosine fusion) is
        unchanged — it still runs in Python
        (``src.ingest.retrieval.rank_chunks``), just over this bounded set
        instead of the whole corpus.

        Column-pruned like ``list_for_corpora`` (#2151): ``embedding`` is
        always ``None`` on the returned dicts — the retrieval layer fetches
        vectors for its lexical shortlist via ``list_embeddings_for_ids``.

        Trade-off, by construction: a query with literally no term overlap
        with any candidate's body text returns no rows here even if some
        chunk's EMBEDDING would have matched by pure cosine similarity —
        there is no vector index behind this table (``embedding`` is a
        plain ``real[]``; ``pgvector`` is a documented future option, see
        ``src.models.collections``), so a corpus-wide unindexed vector scan
        is exactly the unbounded-memory shape this method exists to avoid.
        The filename fallback is unaffected: it has its own bounded
        candidate path, ``search_by_filename``.

        A GIN expression index (``idx_corpus_chunks_text_fts``, migration
        ``0101_corpus_chunks_fts_index``) speeds this query up but is
        not required for correctness — it may be absent on an instance
        whose table was too large to build it in-place at migration time
        (see that migration's docstring for the operator follow-up).

        The bound here is NOT the row ``LIMIT`` — a common single term (a
        production instance measured ~1.07M matches for ``contract`` out of
        14.5M chunks) still matches far more rows than any sane ``limit``,
        and ``ORDER BY ts_rank_cd(...)`` forces Postgres to heap-fetch AND
        re-tokenize (``to_tsvector``) every matching row before ``LIMIT``
        can drop any of them — the GIN index bounds the WHERE clause, not
        the ranking. Measured on that instance: 395s for a 20-row result.
        The actual bound is ``rank_cap`` (``max(limit *
        _RANK_CANDIDATE_MULTIPLIER, _RANK_CANDIDATE_FLOOR)``): an inner
        subquery selects at most ``rank_cap`` matching rows (a real
        optimization fence in Postgres — a subquery with a ``LIMIT`` cannot
        be flattened into the outer query), and only THAT bounded set is
        ranked. Expected on the same instance: well under 2s.

        Trade-off, by construction: when a term matches more than
        ``rank_cap`` chunks, this ranks an arbitrary ``rank_cap``-sized
        subset of the matches, not the globally top-ranked ones — the
        subquery has no ``ORDER BY``, so which rows land in the subset is
        whatever order the planner's scan happens to produce. Accepted
        because (a) ``plainto_tsquery`` is AND-semantics, so a multi-term
        query is already selective enough to stay well under the cap in
        practice, and (b) a single term common enough to blow through
        ``rank_cap`` alone (like "contract" above) carries almost no
        ranking signal to begin with — it appears in a large, roughly
        uniform slice of the corpus, so which slice gets ranked barely
        changes the top results.

        Two passes, ALL-terms then ANY-term (2026-09)
        ---------------------------------------------
        ``plainto_tsquery`` is AND-semantics: every term must occur in the
        SAME chunk. As the only candidate pass that made a multi-word
        natural-language question — the ordinary shape of a question an
        agent asks — return nothing at all on a corpus that plainly
        contained the answer. Observed live: four of six searches in one
        session came back ``results: []``, among them "Riveron AI Execution
        workstreams scope pods sprint"; no single chunk carried all seven
        words, so candidate selection was empty and the document the agent
        was asked to write from was never read. It also destroyed the
        RANKING signal in the pass that did return rows: AND-semantics
        guarantees every candidate contains every query term, so
        ``rank_chunks``'s IDF-weighted overlap scored every one of them
        identically and min-max normalization flattened the lot to exactly
        1.0 — order by chunk id, not by relevance.

        So the AND pass runs FIRST and unchanged (it is the most precise
        candidate set there is, and when it fills ``limit`` nothing else
        runs — the hot path is untouched), and only when it under-fills is
        it TOPPED UP by an any-term pass: one bounded subquery PER term,
        ``UNION ALL``-ed, de-duplicated, then ranked by ``ts_rank_cd``
        against the OR'd tsquery.

        Per-term windows rather than one OR'd query, deliberately: a single
        ``LIMIT`` over an OR'd match lets the corpus's most COMMON term fill
        the whole window (``ai`` matched ~everything in the session above)
        and crowd out the rare term that actually identifies the document
        (``riveron``). A window each guarantees every term contributes
        candidates regardless of how common its neighbours are; which term
        is the discriminating one is then decided by ``rank_chunks``'s IDF
        over the returned set, which is where that judgment belongs.

        Ranking reads the STORED tokenized body (``tsv``, migration
        ``0114_corpus_chunks_tsv``) rather than re-tokenizing ``text``
        (perf follow-up, 2026-09). With the GIN index bounding the WHERE
        clause, the remaining cost of this query was
        ``to_tsvector('simple', c.text)`` evaluated once per matched row
        inside the ORDER BY — measured on a 15M-row instance at 2 s for a
        two-term query with ~4 500 matches, all from shared buffers,
        against 40 ms for a three-term query with a handful (the cost is
        per matched row, not per query). ``tsv`` is written by
        ``add_many`` for every new row and backfilled for older ones (in
        place by the migration on a small table, by
        ``scripts/backfill_corpus_chunks_tsv.py`` on a large one), and the
        ORDER BY wraps it in ``COALESCE(tsv, to_tsvector('simple', text))``
        so a row the backfill has not reached yet ranks exactly as before
        — slower, never wrong, never missing; a partially backfilled table
        is a normal state. The WHERE clause stays on the
        ``to_tsvector('simple', text)`` EXPRESSION on purpose: that is what
        the ``0101`` GIN index is over (an index on the column would not
        serve it), and it is what a NULL-``tsv`` row still satisfies —
        ``tsv @@ query`` would silently drop every row not yet backfilled.

        The ranking sorts NARROW rows, then fetches columns for the top
        ``limit`` only (the ``matched`` → ``ranked`` → join-back shape).
        Sorting the full candidate rows — ``text`` included — was the other
        half of the cost: a few thousand chunk-sized rows exceed the default
        4 MB ``work_mem``, so the top-``limit`` sort ran as an on-disk
        external merge on every query (measured on a 400k-row bench: 8.6 MB
        of temp files for 8 000 candidates, vs a 755 kB in-memory quicksort
        over ``(id, rank)``). The join-back is ``limit`` primary-key
        lookups, milliseconds. Each CTE is referenced once, so Postgres
        inlines both; the ``LIMIT`` inside each is still the optimization
        fence that bounds what gets ranked and what gets fetched. The
        returned dicts carry the same column-pruned set as every other
        candidate fetch here — ``tsv`` and ``rank`` never leave the query.

        The scope's collection and SharePoint rules are applied inside the
        ``matched`` window, before ``LIMIT :rank_cap``, so a row the caller
        cannot read never takes a place in the window.
        """
        rank_cap = max(limit * _RANK_CANDIDATE_MULTIPLIER, _RANK_CANDIDATE_FLOOR)
        readable = scope.readable_chunks("rc")
        source, match = collection_mirror.word_rows(readable.text, _FTS_CONFIG)
        scope_sql, scope_params = self._path_prefix_clause(scope, path_prefix, alias="", formats=formats)
        params: dict[str, Any] = {
            **readable.params,
            "query": query,
            "limit": limit,
            "rank_cap": rank_cap,
            **scope_params,
        }
        with self._engine.connect() as conn:
            scope.tune_search_connection(conn)
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_ALL_TERMS_TIMEOUT_MS}"))
            rows = (
                conn.execute(
                    sa.text(
                        "WITH matched AS ("
                        f"  SELECT id, tsv, text FROM {source} "
                        f"  WHERE {match} @@ plainto_tsquery('{_FTS_CONFIG}', :query) "
                        f"    {scope_sql} "
                        "  LIMIT :rank_cap"
                        "), ranked AS ("
                        f"  SELECT id, ts_rank_cd(COALESCE(tsv, to_tsvector('{_FTS_CONFIG}', text)), "
                        f"                        plainto_tsquery('{_FTS_CONFIG}', :query)) AS rank "
                        "  FROM matched ORDER BY rank DESC, id LIMIT :limit"
                        ") "
                        f"SELECT {_SELECT_CC_NO_EMBED} FROM ranked "
                        "JOIN corpus_chunks cc ON cc.id = ranked.id "
                        "ORDER BY ranked.rank DESC, ranked.id"
                    ),
                    params,
                )
                .mappings()
                .all()
            )
            out = [dict(r, embedding=None) for r in rows]
            if len(out) >= limit:
                return out

            cap = _any_term_cap()
            terms = _fts_terms(query, _ANY_TERM_POOL if cap < _MAX_FTS_TERMS else _MAX_FTS_TERMS)
            if len(terms) < 2:
                # A single-term query's AND pass IS its any-term pass —
                # re-running it would return the identical rows.
                return out
            terms = _without_stop_words(terms)
            if not terms:
                return out
            terms = _longest_terms(terms, cap)
            top_up = self._any_term_candidates_within_budget(
                conn,
                scope,
                terms,
                limit=limit - len(out),
                rank_cap=rank_cap,
                exclude_ids=[str(r["id"]) for r in out],
                path_prefix=path_prefix,
                formats=formats,
            )
            if top_up is None:
                return PartialCandidates(out)
            out.extend(top_up)
        return out

    def _any_term_candidates_within_budget(
        self,
        conn: Any,
        scope: RetrievalScope,
        terms: list[str],
        *,
        limit: int,
        rank_cap: int,
        exclude_ids: list[str],
        path_prefix: str | None,
        formats: list[str] | None = None,
    ) -> list[dict[str, Any]] | None:
        started = time.monotonic()
        try:
            conn.execute(sa.text(f"SET LOCAL statement_timeout = {_ANY_TERM_TIMEOUT_MS}"))
            return self._any_term_candidates(
                conn,
                scope,
                terms,
                limit=limit,
                rank_cap=rank_cap,
                exclude_ids=exclude_ids,
                path_prefix=path_prefix,
                formats=formats,
            )
        except sa.exc.OperationalError as exc:
            if not exceeded_statement_bound(exc):
                raise
            conn.rollback()
            logger.warning(
                "any-term top-up timed out after %.1fs (terms=%d); returning %d all-terms rows as partial",
                time.monotonic() - started,
                len(terms),
                len(exclude_ids),
            )
            return None

    @staticmethod
    def _path_prefix_clause(
        scope: RetrievalScope,
        path_prefix: str | None,
        *,
        alias: str,
        column: str | None = None,
        formats: list[str] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """``(extra WHERE fragment, params)`` narrowing a chunk query to files
        under ``path_prefix`` — ``("", {})`` when no prefix is given.

        Corpus scoping (2026-09). One collection routinely holds every
        client's files at once — a crawled ``00_Customers`` bucket is one
        collection with every engagement's invoices, deal files and
        contracts in it — so "search my accessible collections" was the only
        available scope even when the caller knew the answer lived under one
        folder, and one client's document had to out-rank thousands of
        chunks of everyone else's invoices to be seen. A prefix match on
        ``corpus_files.path`` narrows candidate SELECTION instead of hoping
        ranking sorts it out.

        A prefix is matched literally: LIKE metacharacters in it are escaped
        (``_`` is common in real folder names — ``00_Customers/…`` — and an
        unescaped one is a single-character wildcard).

        ``alias`` is the ``corpus_chunks`` alias to correlate on (``""`` for
        an unaliased table, ``"cc"`` inside the filename JOIN).
        """
        prefix = (path_prefix or "").strip()
        exts = [f.strip().lstrip(".").lower() for f in (formats or []) if f and f.strip()]
        if not prefix and not exts:
            return "", {}
        col = column or (f"{alias}.file_id" if alias else "file_id")
        files = scope.readable_files("pf")
        conds: list[str] = []
        params: dict[str, Any] = dict(files.params)
        if prefix:
            escaped = _like_escape(prefix)
            conds.append("path LIKE :path_prefix ESCAPE '\\'")
            params["path_prefix"] = f"{escaped}%"
        if exts:
            types = []
            names = []
            for i, ext in enumerate(exts):
                types.append(f":fmt_type{i}")
                names.append(f"lower(filename) LIKE :fmt{i} ESCAPE '\\'")
                params[f"fmt_type{i}"] = ext
                params[f"fmt{i}"] = f"%.{_like_escape(ext)}"
            conds.append(
                f"(ltrim(lower(coalesce(file_type, '')), '.') IN ({', '.join(types)})"
                f" OR (coalesce(file_type, '') = '' AND ({' OR '.join(names)})))"
            )
        return f"AND {col} IN (SELECT id FROM {files.text} WHERE {' AND '.join(conds)})", params

    def _any_term_candidates(
        self,
        conn: Any,
        scope: RetrievalScope,
        terms: list[str],
        *,
        limit: int,
        rank_cap: int,
        exclude_ids: list[str],
        path_prefix: str | None = None,
        formats: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """The any-term top-up pass — see ``search_candidates``'s docstring.

        One ``LIMIT``-ed subquery per term (each its own index scan, so a
        rare term is never crowded out by a common one), ``UNION ALL``-ed,
        de-duplicated by chunk id, then ranked against the OR'd tsquery.
        Every term goes through ``plainto_tsquery`` — never a hand-built
        ``to_tsquery`` string — so a token carrying tsquery syntax
        (``&``, ``!``, ``:*``) is data, not an operator.

        Ranks exactly the way the all-terms pass does, and for the same
        reasons (see ``search_candidates``): off the STORED ``tsv`` column
        with ``COALESCE(tsv, to_tsvector(...))`` so a row the backfill has
        not reached still ranks rather than dropping out, while the WHERE
        clause stays on the ``to_tsvector(text)`` EXPRESSION the ``0101``
        GIN index is built over. Narrow rows are sorted and only the top
        ``limit`` fetched, so the two passes cannot rank the same corpus by
        different rules or pay different costs.

        De-duplication is ``GROUP BY id`` with ``MAX(rank)`` rather than
        ``DISTINCT ON``: a chunk's rank is a function of its own row, so
        every duplicate of an id carries the identical value and ``MAX`` is
        just the dedupe. ``DISTINCT ON (id)`` would force ``ORDER BY id``
        first and cost another nesting level to get back to rank order.

        A FINAL any-term leg joins the per-term ones, and it is not
        redundant: the per-term windows are ``rank_cap / len(terms)`` rows
        each, so a query whose matches all sit under ONE term could only
        ever return that term's share — measured at 1 row of a requested 6
        with 30 chunks matching. The caller infers "was the scan capped"
        from ``len(rows) >= limit``, so that short result was then reported
        as complete: the cap silently ate matching documents and said
        nothing, which is the exact failure this whole change set exists to
        remove. The extra leg carries the OR'd query under the caller's own
        ``limit``, so the window always fills from whichever term actually
        has the matches while the per-term legs keep the rare term
        represented. Bounded by ``rank_cap + limit`` rows, one query.
        (PR review on #2420; the DuckDB sibling had this top-up from the
        start, so this also closes a parity gap between the two.)
        """
        if limit <= 0 or not terms:
            return []
        per_term = max(1, rank_cap // len(terms))
        readable = scope.readable_chunks("rc")
        source, match = collection_mirror.word_rows(readable.text, _FTS_CONFIG)
        scope_sql, scope_params = self._path_prefix_clause(scope, path_prefix, alias="", formats=formats)
        params: dict[str, Any] = {
            **readable.params,
            "limit": limit,
            "per_term": per_term,
            **scope_params,
        }
        # The exclusion belongs INSIDE every bounded leg, not only outside
        # the union. Every row the all-terms pass already returned also
        # satisfies these predicates, so a leg that filters afterwards spends
        # part of its own ``LIMIT`` re-selecting rows the outer clause then
        # throws away: the top-up comes back short of the window while
        # unread matches remain, and the caller reads a short result as "the
        # scan was not capped". Same fail-quiet shape as the under-fill this
        # leg was added to fix, one level down. (PR review on #2420.)
        exclude_leg_sql = ""
        if exclude_ids:
            exclude_leg_sql = " AND id <> ALL(:exclude_ids) "
            params["exclude_ids"] = exclude_ids

        legs = []
        for i, term in enumerate(terms):
            params[f"t{i}"] = term
            legs.append(
                f"(SELECT id, tsv, text FROM {source} "
                f" WHERE {match} @@ plainto_tsquery('{_FTS_CONFIG}', :t{i}) "
                f"  {scope_sql} {exclude_leg_sql} "
                " LIMIT :per_term)"
            )
        or_query = " || ".join(f"plainto_tsquery('{_FTS_CONFIG}', :t{i})" for i in range(len(terms)))
        # The fill leg — see the docstring. Under the caller's `limit`, not
        # `per_term`, because its whole job is to make the window fillable
        # when the per-term shares cannot fill it.
        legs.append(
            f"(SELECT id, tsv, text FROM {source} "
            f" WHERE {match} @@ ({or_query}) "
            f"  {scope_sql} {exclude_leg_sql} "
            " LIMIT :limit)"
        )
        # Kept as defensive de-duplication even though every leg now filters:
        # cheap, and it means a future leg added without the predicate cannot
        # leak an already-returned chunk back into the result.
        exclude_sql = ""
        if exclude_ids:
            exclude_sql = "WHERE u.id <> ALL(:exclude_ids) "
        rows = (
            conn.execute(
                sa.text(
                    "WITH matched AS (" + " UNION ALL ".join(legs) + "), ranked AS ("
                    f"  SELECT u.id, MAX(ts_rank_cd(COALESCE(u.tsv, to_tsvector('{_FTS_CONFIG}', u.text)), "
                    f"                              ({or_query}))) AS rank "
                    "  FROM matched u "
                    f"  {exclude_sql}"
                    "   GROUP BY u.id ORDER BY rank DESC, u.id LIMIT :limit"
                    ") "
                    f"SELECT {_SELECT_CC_NO_EMBED} FROM ranked "
                    "JOIN corpus_chunks cc ON cc.id = ranked.id "
                    "ORDER BY ranked.rank DESC, ranked.id"
                ),
                params,
            )
            .mappings()
            .all()
        )
        return [dict(r, embedding=None) for r in rows]

    def search_by_filename(
        self,
        scope: RetrievalScope,
        terms: list[str],
        *,
        limit: int,
        path_prefix: str | None = None,
        formats: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Bounded candidate set of chunks whose FILE's name matches any of
        ``terms`` (P0 OOM fix, 2026-09).

        Backs the filename fallback (``src.ingest.retrieval.
        apply_filename_fallback``) — see the DuckDB sibling's docstring for
        why this is a SEPARATE bounded path from ``search_candidates``
        rather than reusing its (body-text-filtered) result. ``terms`` are
        pre-tokenized by the caller (stopwords/bare extensions already
        stripped — ``retrieval._content_terms``); a plain-``ILIKE``-per-term
        match against ``corpus_files.filename`` rather than Postgres FTS —
        deliberately, so filename matching behaves identically on both
        backends instead of depending on how ``plainto_tsquery`` happens to
        tokenize punctuation-heavy filenames (``quarterly-report.md``).
        Column-pruned (``embedding`` always ``None``) like every candidate
        fetch here. Empty ``terms`` → ``[]``.

        Scoped on BOTH sides of the join (perf follow-up, 2026-09): the
        file row's ``corpus_id`` as well as the chunk's. Filtering
        ``corpus_files`` by collection first lets the planner narrow the
        ``ILIKE`` scan to the caller's collections through
        ``idx_corpus_files_corpus_path`` (leading column ``corpus_id``)
        instead of pattern-matching every filename on the instance — on a
        large instance that was a sequential scan over a few hundred
        thousand file rows per query. A ``%term%`` pattern has no index
        path of its own without the ``pg_trgm`` extension, which this
        schema does not use, so a caller whose grant spans (nearly) every
        collection still pays one pass over ``corpus_files`` — bounded by
        that table, never by ``corpus_chunks``. Semantically the extra
        predicate is fail-closed: a chunk row is a name hit only when its
        file's CURRENT collection is in scope too, so a file moved to a
        collection outside the caller's scope stops answering by name
        under the one it left even while stale chunk rows still carry the
        old ``corpus_id``. Mirrored in the DuckDB sibling so both backends
        agree.

        ``path_prefix`` narrows to files under one folder — see
        ``_path_prefix_clause``. It applies here as well as to the body pass
        because a scoped search that still let a name from OUTSIDE the scope
        answer would not be scoped at all.
        """
        if not terms:
            return []
        readable_files = scope.readable_files("cf")
        readable_chunks = scope.chunks_in_readable_collections("cc")
        params: dict[str, Any] = {**readable_files.params, **readable_chunks.params, "limit": limit}
        clauses = []
        for i, term in enumerate(terms):
            key = f"t{i}"
            clauses.append(f"cf.filename ILIKE :{key}")
            params[key] = f"%{term}%"
        scope_sql, scope_params = self._path_prefix_clause(
            scope, path_prefix, alias="", column="cf.id", formats=formats
        )
        params.update(scope_params)
        matched_terms = " + ".join(f"CAST({clause} AS INTEGER)" for clause in clauses)
        sql = (
            "WITH name_files AS ("
            f"SELECT cf.id AS file_id, ({matched_terms}) AS matched "
            f"FROM {readable_files.text} "
            "WHERE (" + " OR ".join(clauses) + ") "
            "AND EXISTS (SELECT 1 FROM corpus_chunks x WHERE x.file_id = cf.id) "
            f"{scope_sql} "
            "ORDER BY matched DESC, cf.id LIMIT :limit"
            ") "
            f"SELECT {_SELECT_CC_NO_EMBED} "
            f"FROM name_files nf JOIN {readable_chunks.text} ON cc.file_id = nf.file_id "
            "ORDER BY nf.matched DESC, cc.file_id, cc.ordinal LIMIT :limit"
        )
        with self._engine.connect() as conn:
            scope.tune_search_connection(conn)
            rows = conn.execute(sa.text(sql), params).mappings().all()
        return [dict(r, embedding=None) for r in rows]


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
