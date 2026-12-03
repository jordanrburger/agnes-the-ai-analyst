"""DuckDB-backed repository for ``corpus_chunks`` (v82).

One row per text chunk extracted from a ``corpus_files`` document.
``embedding`` is left NULL by this repo (populated in Retrieval slice 4).

Template: src/repositories/corpus_files.py.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import duckdb

from src.search.chunk_ids import chunk_ids
from src.search.chunk_window import CHUNK_WINDOW_SQL
from src.search.words import words

if TYPE_CHECKING:
    from src.search.scope import RetrievalScope
    from src.sharepoint_access.scope import ReadScope

_COLS = [
    "id",
    "corpus_id",
    "file_id",
    "ordinal",
    "text",
    "embedding",
    "section_path",
    "page",
    "bbox",
    "metadata",
    "created_at",
]
_SELECT = ", ".join(_COLS)
# Qualified variant for the JOIN queries below, where `corpus_files` also has
# `id`/`corpus_id`/`created_at` columns and an unqualified SELECT would be
# ambiguous.
_EMBED_DIM = 384

# The retrieval CANDIDATE-SET fetches (``search_candidates`` /
# ``search_by_filename``, and the older ``list_for_corpora``) are
# column-pruned (#2151): every accessible chunk's ``embedding FLOAT[384]``
# used to be materialized into Python on every search, whether or not
# anything downstream read it (measured at ~371 MB RSS for 25k chunks by
# scripts/bench_retrieval.py). None of them selects the embedding column —
# a caller that actually wants vectors for a bounded id set (the retrieval
# layer's shortlist re-rank phase) uses ``list_embeddings_for_ids`` instead.
_COLS_NO_EMBED = [c for c in _COLS if c != "embedding"]
_SELECT_NO_EMBED = ", ".join(_COLS_NO_EMBED)
# Qualified variant for the JOIN query below, where `corpus_files` also has
# `id`/`corpus_id`/`created_at` columns and an unqualified SELECT would be
# ambiguous.
_SELECT_CC_NO_EMBED = ", ".join(f"cc.{c}" for c in _COLS_NO_EMBED)

# Bounds the OR'd ILIKE clause below — a pathologically long query must not
# turn into a pathologically long WHERE clause.
#
# Higher than the PG sibling's ``_MAX_FTS_TERMS`` (8) on purpose, and the
# two are not meant to converge: a term costs one more OR'd predicate in a
# single scan here, and one whole additional index scan there. So a query
# long enough to pass 8 terms gets per-term windows for more of them on this
# backend. The backends were never bit-identical anyway — this one does no
# ranking at all while PG ranks with ``ts_rank_cd`` over a stored tsvector —
# and what the cross-engine contract tests pin is the observable properties
# (multi-word selection, per-term fairness, window filling, scoping), not an
# identical row order. (PR review on #2420.)
_MAX_ILIKE_TERMS = 16


def _collection_clause(scope: RetrievalScope, column: str, file_column: str | None = None) -> tuple[str, list[Any]]:
    readable = scope.accessible_collection_ids
    if readable is None:
        return "TRUE", []
    ids = sorted(readable)
    predicate = f"{column} IN ({', '.join('?' for _ in ids)})" if ids else "FALSE"
    if not (file_column and scope.direct_search_files):
        return predicate, ids
    files, corpora = zip(*scope.direct_search_files, strict=True)
    return (
        f"({predicate} OR ({file_column}, {column}) IN (SELECT unnest(?), unnest(?)))",
        [*ids, list(files), list(corpora)],
    )


def _ilike_terms(text: str) -> list[str]:
    """Lowercased, de-duplicated, order-preserving tokens, capped at
    ``_MAX_ILIKE_TERMS``. Tokenizer for the bounded body-candidate query
    below (the filename path receives pre-tokenized terms from the
    caller)."""
    seen: list[str] = []
    for t in words(text):
        if t not in seen:
            seen.append(t)
        if len(seen) >= _MAX_ILIKE_TERMS:
            break
    return seen


class CorpusChunksRepository:
    """DuckDB twin for the ``corpus_chunks`` table."""

    def __init__(self, conn: duckdb.DuckDBPyConnection) -> None:
        self.conn = conn

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------

    def add_many(self, chunks: list[dict[str, Any]]) -> int:
        """Bulk-insert chunk rows.

        Each dict must contain ``corpus_id``, ``file_id``, ``ordinal``,
        ``text``.  Optional keys: ``embedding`` (list of 384 floats, else NULL),
        ``section_path``, ``page``, ``bbox``, ``metadata``.

        Embeddings are validated to ``_EMBED_DIM`` up front (matching the PG
        sibling) so both backends raise the same ``ValueError`` on a
        wrong-dimension vector before any insert. Inserts run in DuckDB's default
        autocommit mode — like every other repo here. We deliberately do NOT
        wrap them in an explicit transaction: the system DB connection is a
        shared singleton, so a long-held ``BEGIN`` would serialize concurrent
        background-ingest writers and could wrongly fail one. Re-ingest is
        idempotent (the runner clears a file's chunks before re-adding), so a
        partial batch after a mid-loop failure is cleaned up on retry. (The PG
        sibling's ``engine.begin()`` is safe there because it runs on a fresh
        per-call connection, not a shared one.)

        Returns the number of rows inserted.
        """
        if not chunks:
            return 0
        for chunk in chunks:
            emb = chunk.get("embedding")
            if emb is not None and len(emb) != _EMBED_DIM:
                raise ValueError(f"embedding must be {_EMBED_DIM}-dim, got {len(emb)}")
        for chunk_id, chunk in zip(chunk_ids(chunks), chunks):
            self.conn.execute(
                "INSERT INTO corpus_chunks "
                "(id, corpus_id, file_id, ordinal, text, embedding, "
                " section_path, page, bbox, metadata) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (id) DO UPDATE SET corpus_id = EXCLUDED.corpus_id, ordinal = EXCLUDED.ordinal, "
                "page = EXCLUDED.page, bbox = EXCLUDED.bbox, metadata = EXCLUDED.metadata, "
                "created_at = now()" + ("" if chunk.get("embedding") is None else ", embedding = EXCLUDED.embedding"),
                [
                    chunk_id,
                    chunk["corpus_id"],
                    chunk["file_id"],
                    chunk.get("ordinal"),
                    chunk.get("text"),
                    chunk.get("embedding"),
                    chunk.get("section_path"),
                    chunk.get("page"),
                    chunk.get("bbox"),
                    chunk.get("metadata"),
                ],
            )
        return len(chunks)

    def reusable_vectors(self, file_id: str, model: str) -> dict[str, list[float]]:
        return {}

    def park_vectors(self, file_id: str) -> None:
        return None

    def clear_parked_vectors(self, file_id: str) -> None:
        return None

    def delete_for_file(self, file_id: str) -> None:
        """Remove all chunks for the given file (idempotent)."""
        self.conn.execute("DELETE FROM corpus_chunks WHERE file_id = ?", [file_id])

    def reassign_file_corpus(
        self, file_id: str, target_corpus_id: str, *, expected_corpus_id: str | None = None
    ) -> int:
        """Repoint one file's chunks at the collection it now lives in; return
        the count.

        ``corpus_chunks.corpus_id`` is denormalized from ``corpus_files`` and
        is the column body search scopes candidates on
        (``search_candidates``), so a chunk left behind after a move keeps
        answering under the collection the file just left. Called on the
        single-file move path BEFORE the file row itself moves, so that a
        failure there cannot strand the body in the collection the file is
        leaving (``app/api/collections.py::move_file`` explains the ordering,
        and compensates this write if the file-row move then fails). The
        collection-consolidation path re-homes chunks the same way, in bulk.
        Unknown file → 0.

        ``expected_corpus_id`` turns the write into a compare-and-set: only
        rows currently in that collection move. The move endpoint's
        compensation path needs it — putting content back unconditionally
        would drag back rows a CONCURRENT, successful move of the same file
        has since claimed, recreating the leak in a request that did nothing
        wrong.

        Counted via ``RETURNING`` rather than ``rowcount``: DuckDB's DBAPI
        ``rowcount`` is ``-1`` for DML.
        """
        sql = "UPDATE corpus_chunks SET corpus_id = ? WHERE file_id = ?"
        params: list[Any] = [target_corpus_id, file_id]
        if expected_corpus_id is not None:
            sql += " AND corpus_id = ?"
            params.append(expected_corpus_id)
        moved = self.conn.execute(sql + " RETURNING id", params).fetchall()
        return len(moved)

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------

    def list_for_file(self, file_id: str) -> list[dict[str, Any]]:
        """All chunks for one file, ordered by ordinal."""
        rows = self.conn.execute(
            f"SELECT {_SELECT} FROM corpus_chunks WHERE file_id = ? ORDER BY ordinal",
            [file_id],
        ).fetchall()
        return [dict(zip(_COLS, r)) for r in rows]

    def chunk_window(
        self, scope: ReadScope, corpus_id: str, file_id: str, revision: str, chunk_id: str
    ) -> list[dict[str, Any]]:
        if not scope.can_read_corpus(corpus_id):
            return []
        sql = CHUNK_WINDOW_SQL.format(bind="$", files="corpus_files f", chunks="corpus_chunks c")
        rows = self.conn.execute(
            sql, {"corpus_id": corpus_id, "file_id": file_id, "revision": revision, "chunk_id": chunk_id}
        ).fetchall()
        return [dict(zip(("chunk_id", "ordinal", "section_path", "text"), row)) for row in rows]

    def list_text_for_file(self, file_id: str, limit: int | None = None) -> list[str]:
        """Chunk texts for one file in ordinal order — nothing else.

        The whole-file text a preview pages over needs only this column;
        ``list_for_file`` also hauls every chunk's embedding out of the
        database, which a preview never reads.
        """
        rows = self.conn.execute(
            "SELECT text FROM corpus_chunks WHERE file_id = ? ORDER BY ordinal",
            [file_id],
        ).fetchall()
        return [r[0] for r in rows][:limit]

    def file_ids_with_text(self, scope: ReadScope, file_ids: list[str]) -> set[str]:
        if not file_ids:
            return set()
        placeholders = ", ".join("?" for _ in file_ids)
        collection_sql, collection_params = _collection_clause(scope, "corpus_id")
        rows = self.conn.execute(
            f"SELECT DISTINCT file_id FROM corpus_chunks WHERE file_id IN ({placeholders}) "
            f"AND regexp_matches(text, '[^[:space:]]') AND {collection_sql}",
            list(file_ids) + collection_params,
        ).fetchall()
        return {r[0] for r in rows}

    def list_for_corpus(self, corpus_id: str) -> list[dict[str, Any]]:
        """All chunks for an entire corpus, ordered by file_id then ordinal."""
        rows = self.conn.execute(
            f"SELECT {_SELECT} FROM corpus_chunks WHERE corpus_id = ? ORDER BY file_id, ordinal",
            [corpus_id],
        ).fetchall()
        return [dict(zip(_COLS, r)) for r in rows]

    def list_for_corpus_batch(
        self,
        corpus_id: str,
        *,
        after_id: str | None = None,
        limit: int,
        outside_sharepoint_only: bool = False,
    ) -> list[dict[str, Any]]:
        """One bounded, keyset-paginated page of a corpus's chunks, ordered
        by ``id`` ascending (TCRD-296 synthesis C.15 — knowledge-packaging
        memory bound).

        ``list_for_corpus`` materializes an ENTIRE corpus's chunk rows
        (including every ``embedding FLOAT[384]``) in one call — the same
        unbounded-fetch shape ``search_candidates``'s docstring documents an
        OOM incident from on the PG side. This is the bounded alternative a
        caller that must walk a whole corpus (e.g.
        ``src.knowledge_packaging.build_artifact``) uses instead: call
        repeatedly with ``after_id`` set to the previous page's last row's
        ``id`` until a page comes back shorter than ``limit`` (or empty) —
        the caller never holds more than ``limit`` chunk rows in memory at
        once, regardless of corpus size.

        Ordered by ``id`` (not ``file_id, ordinal`` like ``list_for_corpus``)
        because keyset pagination needs a monotonic, unique cursor column —
        ``id`` is the primary key here. Callers that need file/ordinal order
        get it implicitly for free where it matters
        (``src.knowledge_packaging.corpus_fingerprint`` hashes by id already;
        an artifact's insertion order is cosmetic).
        """
        where = "corpus_id = ?"
        params: list[Any] = [corpus_id]
        if outside_sharepoint_only:
            where += " AND file_id IN (SELECT id FROM corpus_files WHERE corpus_id = ?)"
            params.append(corpus_id)
        if after_id is not None:
            where += " AND id > ?"
            params.append(after_id)
        rows = self.conn.execute(
            f"SELECT {_SELECT} FROM corpus_chunks WHERE {where} ORDER BY id LIMIT ?",
            [*params, limit],
        ).fetchall()
        return [dict(zip(_COLS, r)) for r in rows]

    def list_for_corpora(
        self,
        scope: RetrievalScope,
        *,
        query_terms: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Candidate chunks across several corpora, for retrieval (#2151).

        Column-pruned: never selects ``embedding`` (always ``None`` on the
        returned dicts) — the retrieval layer fetches vectors separately,
        only for a bounded shortlist, via ``list_embeddings_for_ids``.

        ``query_terms`` (optional) applies a SQL-side lexical prefilter —
        keep a chunk whose ``text`` contains ANY listed term (case-
        insensitive substring, ``ILIKE``) — used once a corpus is over the
        server's chunk cap so the DB does the narrowing instead of shipping
        every row to Python. Deliberately over-inclusive (a substring
        match, not the whole-word match the Python ranker applies): a
        prefilter must never exclude a chunk the real ranker would have
        scored, only shrink the set it has to look at. Terms are always
        bound as parameters, never interpolated into the SQL text.

        ``limit`` (optional) caps the row count — paired with
        ``query_terms`` when over cap, otherwise omitted so an under-cap
        corpus is fetched in full (unchanged behavior).

        Only the scope's collection set is applied here.
        """
        collection_sql, params = _collection_clause(scope, "corpus_id", "file_id")
        where_extra = ""
        if query_terms:
            term_clause = " OR ".join("text ILIKE ?" for _ in query_terms)
            where_extra = f" AND ({term_clause})"
            params.extend(f"%{term}%" for term in query_terms)
        sql = (
            f"SELECT {_SELECT_NO_EMBED} FROM corpus_chunks "
            f"WHERE {collection_sql}{where_extra} "
            "ORDER BY file_id, ordinal"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(int(limit))
        rows = self.conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(zip(_COLS_NO_EMBED, r))
            d["embedding"] = None
            out.append(d)
        return out

    def count_for_corpora(self, scope: RetrievalScope) -> int:
        """Cheap ``COUNT(*)`` over the scope's collections — the precheck that
        decides whether ``list_for_corpora`` needs the cap/prefilter path
        (#2151)."""
        collection_sql, params = _collection_clause(scope, "corpus_id", "file_id")
        row = self.conn.execute(f"SELECT COUNT(*) FROM corpus_chunks WHERE {collection_sql}", params).fetchone()
        return int(row[0]) if row else 0

    def count_for_corpus(
        self, corpus_id: str, *, limit: int | None = None, outside_sharepoint_only: bool = False
    ) -> int:
        """Unscoped chunk count of one corpus, for the packaging job."""
        where = "corpus_id = ?"
        params: list[Any] = [corpus_id]
        if outside_sharepoint_only:
            where += " AND file_id IN (SELECT id FROM corpus_files WHERE corpus_id = ?)"
            params.append(corpus_id)
        query = f"SELECT COUNT(*) FROM corpus_chunks WHERE {where}"
        if limit is not None:
            query = f"SELECT COUNT(*) FROM (SELECT 1 FROM corpus_chunks WHERE {where} LIMIT ?) AS bounded"
            params.append(limit)
        row = self.conn.execute(query, params).fetchone()
        return int(row[0]) if row else 0

    def list_embeddings_for_ids(self, scope: RetrievalScope, ids: list[str]) -> dict[str, list[float]]:
        """``{chunk_id: embedding}`` for the given ids that HAVE a stored
        vector (#2151) — phase 2 of the retrieval layer's two-phase hybrid
        fetch: rank lexically over ``list_for_corpora``'s (embedding-less)
        candidates first, then fetch vectors only for that shortlist. An id
        with no stored embedding (or that does not exist) is simply absent
        from the returned mapping, as is an id outside the scope's
        collections. Empty ``ids`` → ``{}``."""
        if not ids:
            return {}
        placeholders = ", ".join("?" for _ in ids)
        collection_sql, collection_params = _collection_clause(scope, "corpus_id", "file_id")
        rows = self.conn.execute(
            f"SELECT id, embedding FROM corpus_chunks WHERE id IN ({placeholders}) AND {collection_sql}",
            list(ids) + collection_params,
        ).fetchall()
        return {r[0]: list(r[1]) for r in rows if r[1] is not None}

    def list_missing_embeddings(self, *, after_id: str | None, limit: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, text FROM corpus_chunks "
            "WHERE embedding IS NULL AND text IS NOT NULL AND text <> '' AND id > ? "
            "ORDER BY id LIMIT ?",
            [after_id or "", limit],
        ).fetchall()
        return [{"id": r[0], "text": r[1]} for r in rows]

    def set_missing_embeddings(self, vectors: dict[str, list[float]]) -> int:
        for embedding in vectors.values():
            if len(embedding) != _EMBED_DIM:
                raise ValueError(f"embedding must be {_EMBED_DIM}-dim, got {len(embedding)}")
        updated = 0
        for chunk_id, embedding in vectors.items():
            row = self.conn.execute(
                "UPDATE corpus_chunks SET embedding = ? WHERE id = ? AND embedding IS NULL RETURNING id",
                [list(embedding), chunk_id],
            ).fetchone()
            updated += 1 if row else 0
        return updated

    def list_files_missing_pages(self, *, after_file_id: str | None, limit: int) -> list[str]:
        """File ids with at least one page-less chunk, ascending, keyset-paginated."""
        rows = self.conn.execute(
            "SELECT f.id FROM corpus_files f WHERE f.id > ? "
            "AND EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.file_id = f.id AND c.page IS NULL) "
            "ORDER BY f.id LIMIT ?",
            [after_file_id or "", limit],
        ).fetchall()
        return [r[0] for r in rows]

    def list_chunk_pages(self, file_id: str) -> list[dict[str, Any]]:
        """One file's chunks as ``id``/``ordinal``/``text``/``page``, by ordinal — no embeddings."""
        rows = self.conn.execute(
            "SELECT id, ordinal, text, page FROM corpus_chunks WHERE file_id = ? ORDER BY ordinal",
            [file_id],
        ).fetchall()
        return [{"id": r[0], "ordinal": r[1], "text": r[2], "page": r[3]} for r in rows]

    def set_missing_pages(self, pages: dict[str, int]) -> int:
        """Set ``page`` on chunks that have none; a chunk that already has one is left alone."""
        updated = 0
        for chunk_id, page in pages.items():
            row = self.conn.execute(
                "UPDATE corpus_chunks SET page = ? WHERE id = ? AND page IS NULL RETURNING id",
                [int(page), chunk_id],
            ).fetchone()
            updated += 1 if row else 0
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
        """Bounded, lexically-filtered candidate set for retrieval (P0 OOM
        fix, 2026-09 — see ``CorpusChunksPgRepository.search_candidates``
        for the production incident and the full design).

        Replaces ``list_for_corpora`` on the ``src.ingest.retrieval.search``
        path: DuckDB has no full-text index wired for this table, so this is
        a plain any-term ``ILIKE`` prefilter (each query token OR'd) plus
        ``LIMIT`` rather than ranked FTS — acceptable at the scale a
        DuckDB-backed app-state install reaches (the backend is frozen and
        never grows past what it already is; the 10M-row incident this
        fixes is Postgres-only). Column-pruned like ``list_for_corpora``
        (#2151): ``embedding`` is always ``None`` on the returned dicts —
        the retrieval layer fetches vectors for its shortlist via
        ``list_embeddings_for_ids``. A query with
        no indexable tokens → ``[]``.

        Two things the 2026-09 multi-word fix changed, and one it did not.

        Not changed: this backend has ALWAYS been any-term (each token
        OR'd), which is why the multi-word-SELECTION bug — a
        natural-language question selecting no candidates at all because no
        single chunk carried every word — was Postgres-only. That sibling
        selected with ``plainto_tsquery`` alone, whose semantics are AND.

        Changed: per-term FAIRNESS, mirroring the PG sibling in this
        backend's own flavor. One OR'd ``LIMIT`` lets the query's commonest
        term consume the whole window and crowd out the rare term that
        identifies the document — with four chunks and a window of two, the
        single chunk containing the rare term was dropped, so this is not a
        large-corpus-only concern; any FILLED window has it. Each term now
        gets a reserved share of the window (``ceil(limit / len(terms))``),
        and the remainder is topped up by the original OR'd query, so a
        query whose only matching term is one of eight still fills its
        window instead of being starved by the reservation. Ordering within
        the candidate set is not meaningful either way — ``rank_chunks``
        re-sorts it — so only WHICH rows survive the cap changes.

        The reserved rows are INTERLEAVED, not concatenated per term:
        appending each term's whole block in query order meant the final
        ``[:limit]`` slice charged all the overflow to the LAST terms, and
        it is exactly the DISTINCTIVE term that tends to sit late in a
        natural-language question. One row per term per round spreads the
        loss across rounds instead. (PR review on #2420.)

        What that does NOT fix, stated plainly: when ``limit`` is smaller
        than the term count there is only ONE round, so the slice still
        keeps the first ``limit`` terms and drops the rest. No ordering can
        fix that — the window cannot represent 8 terms in 5 slots — and
        choosing WHICH terms deserve the slots needs a rarity signal this
        layer deliberately does not have (see the PG sibling's
        ``_MAX_FTS_TERMS`` note on why no stopword list is copied here).
        It is also unreachable in any sane configuration: ``limit`` is the
        retrieval cap, ``min(knowledge.retrieval.max_candidate_chunks,
        collections.search_max_chunks)``, default 5000 against at most 16
        terms — so each term's share is 313 rows and the reservation does
        not truncate at all. Reaching the biased branch takes a cap set
        below the number of words in the query.

        The single-term case is unchanged by construction: one term's share
        IS the whole window, so it runs exactly the query it always did.

        ``path_prefix`` narrows to files under one folder; see the PG
        sibling's ``_path_prefix_clause`` for why.
        """
        terms = _ilike_terms(query)
        if not terms:
            return []
        rows: list[Any] = []
        seen: set[str] = set()
        if len(terms) > 1:
            share = -(-limit // len(terms))  # ceil, so every term gets >= 1
            per_term = [
                self._ilike_candidates(scope, [term], limit=share, path_prefix=path_prefix, formats=formats)
                for term in terms
            ]
            # Round-robin: one row per term per round, so the `[:limit]`
            # slice below cannot charge the whole overflow to the terms that
            # happen to come last (see the docstring).
            for depth in range(share):
                for term_rows in per_term:
                    if depth >= len(term_rows):
                        continue
                    row = term_rows[depth]
                    if row[0] not in seen:
                        seen.add(row[0])
                        rows.append(row)
        # Top up (or, for a single term, fill) from the plain any-term query:
        # de-duplication can leave the reserved shares short, and a query
        # whose matches all sit under one term must not be capped at that
        # term's share.
        if len(rows) < limit:
            for row in self._ilike_candidates(scope, terms, limit=limit, path_prefix=path_prefix, formats=formats):
                if row[0] in seen:
                    continue
                seen.add(row[0])
                rows.append(row)
                if len(rows) >= limit:
                    break
        return [dict(zip(_COLS_NO_EMBED, r), embedding=None) for r in rows[:limit]]

    def _ilike_candidates(
        self,
        scope: RetrievalScope,
        terms: list[str],
        *,
        limit: int,
        path_prefix: str | None = None,
        formats: list[str] | None = None,
    ) -> list[Any]:
        """Raw rows for chunks matching ANY of ``terms``, bounded by ``limit``.

        The one query ``search_candidates`` used to be, factored out so it
        can serve both a single term's reserved share and the any-term
        top-up without the two drifting apart. Returns raw tuples (the
        caller builds the dicts) so the de-duplication above can key on
        ``row[0]`` — ``id``, the first column of ``_SELECT_NO_EMBED`` —
        without materializing a dict per candidate it may discard.
        """
        collection_sql, collection_params = _collection_clause(scope, "corpus_id", "file_id")
        term_clause = " OR ".join("text ILIKE ?" for _ in terms)
        scope_sql, scope_params = self._path_prefix_clause(scope, path_prefix, alias="", formats=formats)
        params: list[Any] = collection_params + [f"%{t}%" for t in terms] + scope_params + [limit]
        return self.conn.execute(
            f"SELECT {_SELECT_NO_EMBED} FROM corpus_chunks "
            f"WHERE {collection_sql} AND ({term_clause}) {scope_sql} "
            f"ORDER BY file_id, ordinal LIMIT ?",
            params,
        ).fetchall()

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
        apply_filename_fallback``): body-text candidate selection
        (``search_candidates``) is lexical-first over CHUNK TEXT, so a file
        findable only by its NAME — the whole reason the fallback exists,
        see the module docstring in ``src.ingest.retrieval`` — would never
        reach the candidate set on a corpus large enough to hit the cap.
        ``terms`` are pre-tokenized by the caller (stopwords/extensions
        already stripped — see ``retrieval._content_terms``); this method
        does no NLP of its own, just an OR'd ``ILIKE`` per term.
        Column-pruned (``embedding`` always ``None``) like every candidate
        fetch here. Empty ``terms`` → ``[]``.

        Scoped on both sides of the join — the file row's current
        ``corpus_id`` as well as the chunk's — mirroring the PG sibling
        (see its docstring for the index path this enables there and for
        the fail-closed reading: a file moved to a collection outside the
        caller's scope no longer answers by name under the one it left,
        even while stale chunk rows still carry the old ``corpus_id``).

        ``path_prefix`` narrows to files under one folder, exactly as on the
        body pass — a scoped search that let a name from OUTSIDE the scope
        answer would not be scoped at all. It reads the FILE row's
        ``corpus_id`` too, so it enforces the same fail-closed property
        independently whenever a prefix is given.
        """
        if not terms:
            return []
        chunk_sql, chunk_params = _collection_clause(scope, "cc.corpus_id", "cc.file_id")
        file_sql, file_params = _collection_clause(scope, "cf.corpus_id", "cf.id")
        term_clause = " OR ".join("cf.filename ILIKE ?" for _ in terms)
        matched_terms = " + ".join("CAST(cf.filename ILIKE ? AS INTEGER)" for _ in terms)
        scope_sql, scope_params = self._path_prefix_clause(scope, path_prefix, alias="cc", formats=formats)
        patterns = [f"%{t}%" for t in terms]
        params: list[Any] = chunk_params + file_params + patterns + scope_params + patterns + [limit]
        rows = self.conn.execute(
            f"SELECT {_SELECT_CC_NO_EMBED} FROM corpus_chunks cc "
            f"JOIN corpus_files cf ON cf.id = cc.file_id "
            f"WHERE {chunk_sql} AND {file_sql} "
            f"AND ({term_clause}) {scope_sql} "
            f"ORDER BY ({matched_terms}) DESC, cc.file_id, cc.ordinal LIMIT ?",
            params,
        ).fetchall()
        return [dict(zip(_COLS_NO_EMBED, r), embedding=None) for r in rows]

    @staticmethod
    def _path_prefix_clause(
        scope: RetrievalScope,
        path_prefix: str | None,
        *,
        alias: str,
        formats: list[str] | None = None,
    ) -> tuple[str, list[Any]]:
        """``(extra WHERE fragment, positional params)`` narrowing to files
        under ``path_prefix`` — ``("", [])`` when no prefix is given.

        Mirrors ``CorpusChunksPgRepository._path_prefix_clause`` (see it for
        why corpus scoping exists) with DuckDB's positional placeholders and
        ``IN (...)`` corpus list. The prefix is matched literally: LIKE
        metacharacters are escaped, because ``_`` is ordinary in a real
        folder name (``00_Customers/…``) and unescaped it is a wildcard.
        """
        prefix = (path_prefix or "").strip()
        exts = [f.strip().lstrip(".").lower() for f in (formats or []) if f and f.strip()]
        if not prefix and not exts:
            return "", []
        col = f"{alias}.file_id" if alias else "file_id"
        collection_sql, collection_params = _collection_clause(scope, "corpus_id", "id")
        where = collection_sql
        params: list[Any] = list(collection_params)
        if prefix:
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where += " AND path LIKE ? ESCAPE '\\'"
            params.append(f"{escaped}%")
        if exts:
            marks = ", ".join("?" for _ in exts)
            by_name = " OR ".join("lower(filename) LIKE ? ESCAPE '\\'" for _ in exts)
            where += (
                f" AND (ltrim(lower(coalesce(file_type, '')), '.') IN ({marks})"
                f" OR (coalesce(file_type, '') = '' AND ({by_name})))"
            )
            params.extend(exts)
            params.extend(f"%.{_like_escape(e)}" for e in exts)
        return f"AND {col} IN (SELECT id FROM corpus_files WHERE {where})", params


def _like_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
