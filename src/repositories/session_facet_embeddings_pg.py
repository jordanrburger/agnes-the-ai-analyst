"""Embedding tier for session-analysis clustering (design 2026-09-16).

PG-ONLY under the A3 ratchet. Written by the assign job, read by the fit job.

The cache key is ``(text_sha256, embedding_version, embedding_model)``, and
all three are load-bearing (``embedding_model`` added in ``0140_session_
facet_embeddings_model`` — Devin review, PR #2746 / FIX 1). ``text_sha256``
alone misses a model or normalization change, because it is computed from the
composed text and does not move when only ``EMBEDDING_VERSION`` does.
``embedding_version`` alone misses a MODEL SWITCH that leaves the version
constant unchanged: ``AGNES_EMBED_MODEL`` (``src/ingest/embeddings.py``) lets
an operator point at a different 384-dim model independently of the code, and
without the model in the identity, old rows embedded under the previous model
would keep reading as cache hits while newly-embedded rows joined a different
vector space — a later fit would blend both in one KMeans run: valid floats,
incoherent topics, no error.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import Engine, delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert

from src.brain_testing.visibility import visible
from src.ingest.embeddings import BUILTIN_MODELS, builtin_dimension
from src.models.session_facets import SessionFacet
from src.session_analysis.facet_text import EMBEDDING_VERSION
from src.models.session_topics import SessionFacetEmbedding


class SessionFacetEmbeddingsPgRepository:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def get_states(self, embedding_model: str | None = None) -> dict[tuple[str, str], tuple[str, int, str | None]]:
        """Every stored ``(key -> (sha, version, model))`` — one query, not one per row.

        ``model`` (FIX 1, Devin review PR #2746) completes the cache identity
        started by ``sha``/``version``: a row written before ``embedding_model``
        existed reads back as ``None`` here, which correctly compares UNEQUAL
        to any real ``embedding_model_name()`` and forces exactly one re-embed.

        Without ``embedding_model`` a facet stored under two models appears once,
        with the state of one of them: use that form to test whether a key exists,
        and pass the model to read a state.
        """
        stmt = select(
            SessionFacetEmbedding.source,
            SessionFacetEmbedding.thread_id,
            SessionFacetEmbedding.text_sha256,
            SessionFacetEmbedding.embedding_version,
            SessionFacetEmbedding.embedding_model,
        ).where(visible(SessionFacetEmbedding.__table__))
        if embedding_model is not None:
            stmt = stmt.where(SessionFacetEmbedding.embedding_model == embedding_model)
        with self._engine.connect() as conn:
            return {(r[0], r[1]): (r[2], r[3], r[4]) for r in conn.execute(stmt)}

    def upsert_many(self, rows: list[dict[str, Any]], keep_other_models: bool = False) -> int:
        """Insert or replace embeddings. A re-embed REPLACES; it never appends.

        Validates every row's ``embedding`` length up front, before any
        insert round-trip — the same shape as ``corpus_chunks_pg.py``'s
        ``add_many``, so a wrong-dimension vector never reaches a fit that
        would silently blend two vector spaces (or crash a numpy stack on a
        ragged array) many ticks later.
        """
        if not rows:
            return 0
        dims = {name: dim for name, dim in BUILTIN_MODELS.values()}
        for row in rows:
            embedding = row.get("embedding")
            dim = dims.get(row.get("embedding_model")) or builtin_dimension()
            if embedding is not None and len(embedding) != dim:
                raise ValueError(f"embedding must be {dim}-dim, got {len(embedding)}")
        table = SessionFacetEmbedding.__table__
        stmt = pg_insert(table).values(rows)
        update_cols = {
            c.name: stmt.excluded[c.name]
            for c in table.columns
            if c.name not in ("source", "thread_id", "embedding_model")
        }
        stmt = stmt.on_conflict_do_update(index_elements=["source", "thread_id", "embedding_model"], set_=update_cols)
        with self._engine.begin() as conn:
            conn.execute(stmt)
            if not keep_other_models:
                for model in {row["embedding_model"] for row in rows}:
                    conn.execute(
                        delete(table).where(
                            tuple_(table.c.source, table.c.thread_id).in_(
                                [(row["source"], row["thread_id"]) for row in rows if row["embedding_model"] == model]
                            )
                            & (table.c.embedding_model != model)
                        )
                    )
        return len(rows)

    def delete_other_models(self, keep: list[str]) -> int:
        table = SessionFacetEmbedding.__table__
        with self._engine.begin() as conn:
            result = conn.execute(delete(table).where(table.c.embedding_model.not_in(keep)))
        return result.rowcount if result.rowcount is not None else 0

    def stored_models(self) -> set[str]:
        key_by_name = {name: key for key, (name, _) in BUILTIN_MODELS.items()}
        with self._engine.connect() as conn:
            names = (
                conn.execute(
                    select(SessionFacetEmbedding.embedding_model)
                    .where(visible(SessionFacetEmbedding.__table__))
                    .distinct()
                )
                .scalars()
                .all()
            )
        return {key_by_name[n] for n in names if n in key_by_name}

    def has_missing_embeddings(self, model: str) -> bool:
        from contextlib import closing

        from src.repositories import session_facets_repo
        from src.session_analysis.facet_text import compose_facet_text, text_sha256

        name = BUILTIN_MODELS[model][0]
        states = self.get_states(name)
        with closing(session_facets_repo().iter_text_facets()) as facets:
            for row in facets:
                text = (
                    None if row.get("is_probe") else compose_facet_text(row.get("task_label"), row.get("task_summary"))
                )
                if text is None:
                    continue
                if states.get((row["source"], row["thread_id"])) != (text_sha256(text), EMBEDDING_VERSION, name):
                    return True
        return False

    def load_for_version(self, embedding_version: int, embedding_model: str) -> list[dict[str, Any]]:
        """Every embedding at the CURRENT version AND model — the fit's input.

        Filtering by version here is belt-and-braces beside the assign job's
        own predicate: the run-level check already treats a version mismatch
        as fully invalid, so the fit should not trust the tier above it to
        have been cleaned. ``embedding_model`` (FIX 1, Devin review PR #2746)
        is the same belt-and-braces guard for a model switch that left
        ``embedding_version`` untouched: without it, a half-migrated corpus
        (some rows re-embedded under the new model, some not yet reached by
        ``max_embed_per_run``'s per-tick cap) would let this fit blend two
        vector spaces in one KMeans run.
        """
        stmt = (
            select(
                SessionFacetEmbedding.source,
                SessionFacetEmbedding.thread_id,
                SessionFacetEmbedding.embedding,
            )
            .where(
                (SessionFacetEmbedding.embedding_version == embedding_version)
                & (SessionFacetEmbedding.embedding_model == embedding_model)
                & visible(SessionFacetEmbedding.__table__)
            )
            .order_by(SessionFacetEmbedding.source, SessionFacetEmbedding.thread_id)
        )
        with self._engine.connect() as conn:
            return [{"source": r[0], "thread_id": r[1], "embedding": list(r[2])} for r in conn.execute(stmt)]

    def delete_many(self, keys: list[tuple[str, str]]) -> int:
        """Remove embeddings for facets that no longer compose to any text.

        FIX 6 (Devin review, PR #2746): ``_embed_pending`` skips a row whose
        ``compose_facet_text`` returns ``None`` — extraction produced nothing
        to embed — but a PREVIOUSLY stored embedding for that same row was
        left in place indefinitely: pinned at its old version/model forever,
        and loaded into every future fit alongside genuinely current vectors.
        A re-extraction that clears a conversation's ``task_label``/
        ``task_summary`` (a corrected row, or a manual admin edit) must
        retract its embedding too, not merely skip re-embedding it.
        """
        if not keys:
            return 0
        table = SessionFacetEmbedding.__table__
        stmt = delete(table).where(tuple_(table.c.source, table.c.thread_id).in_(keys))
        with self._engine.begin() as conn:
            result = conn.execute(stmt)
        return result.rowcount if result.rowcount is not None else 0

    def pending_count(self, embedding_version: int, embedding_model: str) -> int:
        """Analysed conversations with no current (version- and model-matching) embedding.

        Reported separately from drift and never folded into it: drift is
        computed over rows that HAVE an assignment, so a growing never-embedded
        backlog is invisible to it. One number answers "are the topics still
        true"; this one answers "are the topics still about everything".

        Excludes rows with no composable text (FIX 5, whole-branch review): a
        row where both ``task_label`` and ``task_summary`` are NULL/blank has
        nothing ``compose_facet_text`` (``src/session_analysis/facet_text.py``)
        can build, so ``_embed_pending`` deliberately skips it forever (and,
        per FIX 6 above, deletes any stale embedding such a row already had).
        Counting it here made a handful of extraction failures look like a
        backlog that never drains to zero, when the page's own label —
        "conversations analysed but not yet embedded" — promises it should.
        The predicate mirrors ``compose_facet_text``'s own strip-then-check:
        ``trim(x) != ''`` is NULL (excluded from the WHERE) for a NULL column
        exactly like it is for one holding only whitespace, so an
        all-whitespace facet is skipped the same way a NULL one is.

        ``embedding_model`` (FIX 1, Devin review PR #2746): a row embedded
        under a DIFFERENT model at the SAME version is exactly as pending as
        one with no embedding at all — without this clause, switching
        ``AGNES_EMBED_MODEL`` without bumping ``EMBEDDING_VERSION`` would
        silently report a zero backlog while every row still needed re-embedding.
        """
        has_text = (func.trim(SessionFacet.task_label) != "") | (func.trim(SessionFacet.task_summary) != "")
        joined = (
            select(func.count())
            .select_from(
                SessionFacet.__table__.outerjoin(
                    SessionFacetEmbedding.__table__,
                    (SessionFacet.source == SessionFacetEmbedding.source)
                    & (SessionFacet.thread_id == SessionFacetEmbedding.thread_id)
                    & (SessionFacetEmbedding.embedding_model == embedding_model)
                    & visible(SessionFacetEmbedding.__table__),
                )
            )
            .where(
                (
                    (SessionFacetEmbedding.source.is_(None))
                    | (SessionFacetEmbedding.embedding_version != embedding_version)
                    # is_distinct_from, NOT `!=`: migration 0141 adds this column
                    # nullable and leaves every pre-existing row NULL because its
                    # producer is unknown. In SQL `NULL != 'x'` is NULL, not true, so
                    # a `!=` predicate drops exactly the rows that most need
                    # re-embedding — the backlog reads as empty while they are stale.
                    | (SessionFacetEmbedding.embedding_model.is_distinct_from(embedding_model))
                )
                & has_text
                & visible(SessionFacet.__table__)
            )
        )
        with self._engine.connect() as conn:
            return int(conn.execute(joined).scalar_one())
