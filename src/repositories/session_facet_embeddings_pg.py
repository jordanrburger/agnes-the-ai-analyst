"""Embedding tier for session-analysis clustering (design 2026-09-16).

PG-ONLY under the A3 ratchet. Written by the assign job, read by the fit job.

The cache key is ``(text_sha256, embedding_version)``, and BOTH halves are
load-bearing. ``text_sha256`` alone misses a model or normalization change,
because it is computed from the composed text and does not move when only
``EMBEDDING_VERSION`` does — which would silently leave rows embedded under an
old model and let a later fit blend two vector spaces in one KMeans run.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.models.session_facets import SessionFacet
from src.models.session_topics import SessionFacetEmbedding

# Mirrors src/repositories/corpus_chunks_pg.py's ``_EMBED_DIM`` — same 384-dim
# bge-small space (src/ingest/embeddings.py::EMBED_DIM), duplicated per-module
# rather than cross-imported from a sibling repo's private constant (see that
# module's own comment on the same choice). ``src/models/session_topics.py``
# claims this is validated "on the same rule" as corpus_chunks; this constant
# and the check below are what make that claim true rather than a comment
# that lies.
_EMBED_DIM = 384


class SessionFacetEmbeddingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_states(self) -> dict[tuple[str, str], tuple[str, int]]:
        """Every stored ``(key -> (sha, version))`` — one query, not one per row."""
        stmt = select(
            SessionFacetEmbedding.source,
            SessionFacetEmbedding.thread_id,
            SessionFacetEmbedding.text_sha256,
            SessionFacetEmbedding.embedding_version,
        )
        with self._engine.connect() as conn:
            return {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(stmt)}

    def upsert_many(self, rows: list[dict[str, Any]]) -> int:
        """Insert or replace embeddings. A re-embed REPLACES; it never appends.

        Validates every row's ``embedding`` length up front, before any
        insert round-trip — the same shape as ``corpus_chunks_pg.py``'s
        ``add_many``, so a wrong-dimension vector never reaches a fit that
        would silently blend two vector spaces (or crash a numpy stack on a
        ragged array) many ticks later.
        """
        if not rows:
            return 0
        for row in rows:
            embedding = row.get("embedding")
            if embedding is not None and len(embedding) != _EMBED_DIM:
                raise ValueError(f"embedding must be {_EMBED_DIM}-dim, got {len(embedding)}")
        table = SessionFacetEmbedding.__table__
        stmt = pg_insert(table).values(rows)
        update_cols = {c.name: stmt.excluded[c.name] for c in table.columns if c.name not in ("source", "thread_id")}
        stmt = stmt.on_conflict_do_update(index_elements=["source", "thread_id"], set_=update_cols)
        with self._engine.begin() as conn:
            conn.execute(stmt)
        return len(rows)

    def load_for_version(self, embedding_version: int) -> list[dict[str, Any]]:
        """Every embedding at the CURRENT version — the fit's input.

        Filtering by version here is belt-and-braces beside the assign job's
        own predicate: the run-level check already treats a version mismatch
        as fully invalid, so the fit should not trust the tier above it to
        have been cleaned.
        """
        stmt = (
            select(
                SessionFacetEmbedding.source,
                SessionFacetEmbedding.thread_id,
                SessionFacetEmbedding.embedding,
            )
            .where(SessionFacetEmbedding.embedding_version == embedding_version)
            .order_by(SessionFacetEmbedding.source, SessionFacetEmbedding.thread_id)
        )
        with self._engine.connect() as conn:
            return [{"source": r[0], "thread_id": r[1], "embedding": list(r[2])} for r in conn.execute(stmt)]

    def pending_count(self, embedding_version: int) -> int:
        """Analysed conversations with no current embedding.

        Reported separately from drift and never folded into it: drift is
        computed over rows that HAVE an assignment, so a growing never-embedded
        backlog is invisible to it. One number answers "are the topics still
        true"; this one answers "are the topics still about everything".

        Excludes rows with no composable text (FIX 5, whole-branch review): a
        row where both ``task_label`` and ``task_summary`` are NULL/blank has
        nothing ``compose_facet_text`` (``src/session_analysis/facet_text.py``)
        can build, so ``_embed_pending`` deliberately skips it forever, on
        every tick. Counting it here made a handful of extraction failures
        look like a backlog that never drains to zero, when the page's own
        label — "conversations analysed but not yet embedded" — promises it
        should. The predicate mirrors ``compose_facet_text``'s own
        strip-then-check: ``trim(x) != ''`` is NULL (excluded from the WHERE)
        for a NULL column exactly like it is for one holding only whitespace,
        so an all-whitespace facet is skipped the same way a NULL one is.
        """
        has_text = (func.trim(SessionFacet.task_label) != "") | (func.trim(SessionFacet.task_summary) != "")
        joined = (
            select(func.count())
            .select_from(
                SessionFacet.__table__.outerjoin(
                    SessionFacetEmbedding.__table__,
                    (SessionFacet.source == SessionFacetEmbedding.source)
                    & (SessionFacet.thread_id == SessionFacetEmbedding.thread_id),
                )
            )
            .where(
                (
                    (SessionFacetEmbedding.source.is_(None))
                    | (SessionFacetEmbedding.embedding_version != embedding_version)
                )
                & has_text
            )
        )
        with self._engine.connect() as conn:
            return int(conn.execute(joined).scalar_one())
