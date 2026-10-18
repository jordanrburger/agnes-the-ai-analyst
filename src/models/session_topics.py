"""Clustering tiers for session analysis (design 2026-09-16).

FOUR tables, one Alembic revision, all PG-ONLY under the A3 ratchet
(``CLAUDE.md`` -> "Dual-backend discipline"): no DuckDB siblings, no
``src/db.py`` step, registered ``PG``-only in ``src.repositories._REGISTRY``.

Why the embedding is its own table rather than a column on ``session_facets``:
``SessionFacetsPgRepository.upsert`` builds its ``ON CONFLICT DO UPDATE`` set
from EVERY non-PK column, so an ``embedding`` column there would be
overwritten on every re-extraction — including with ``NULL`` by a facets
driver running on an image with no embedder. The split is forced by the
existing write path.

Why assignments are run-scoped rather than a column on the facet row: a fit
that dies halfway then leaves a ``status='failed'`` run BESIDE an untouched
``active`` one, instead of leaving the corpus half-old and half-new with
nothing recording which half is which.

``sa.ARRAY(sa.REAL)`` rather than pgvector: pgvector is not installed anywhere
in this codebase (no migration issues ``CREATE EXTENSION vector``), and taking
on a Postgres extension dependency for k=125 centroid comparisons is out of
proportion. Note this is NOT the reason ``corpus_chunks.embedding`` uses
``real[]`` — that one matches DuckDB's ``FLOAT[384]`` precision for
round-trip parity, which a PG-only table has no need of.

Every ``server_default`` below mirrors the literal in
``migrations/versions/0146_session_topics.py`` exactly —
``compare_server_default=True`` in ``tests/db_pg/test_alembic_roundtrip.py``
diffs the two, so a client-side-only ``default=`` reads as drift even when
type and nullability already agree.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    REAL,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionFacetEmbedding(Base):
    """One vector per analysed conversation, keyed by the facet row it came from."""

    __tablename__ = "session_facet_embeddings"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)

    #: sha256 of the composed facet text. The embedding cache key, alongside
    #: ``embedding_version`` and ``embedding_model`` below — and NOT
    #: ``conversation_end``: a re-extraction that produces identical text
    #: correctly skips the re-embed.
    text_sha256: Mapped[str] = mapped_column(String, nullable=False)
    embedding_version: Mapped[int] = mapped_column(Integer, nullable=False)
    #: The model that produced ``embedding`` (``src.ingest.embeddings.
    #: embedding_model_name()``), added in ``0147_facet_embedding_model``
    #: (Devin review, PR #2746 / FIX 1). ``AGNES_EMBED_MODEL`` lets an
    #: operator switch models independently of ``embedding_version``, so the
    #: cache identity needs this third field or a model switch would silently
    #: keep serving old-model rows as hits. Nullable: a row written before
    #: this column existed has a genuinely unknown model, and that must
    #: compare UNEQUAL to any real model name — forcing one re-embed, not a
    #: false cache hit.
    embedding_model: Mapped[str | None] = mapped_column(String, nullable=True)
    embedding: Mapped[list[float]] = mapped_column(ARRAY(REAL), nullable=False)
    embedded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        ForeignKeyConstraint(
            ["source", "thread_id"],
            ["session_facets.source", "session_facets.thread_id"],
            ondelete="CASCADE",
        ),
        # The assign job's staleness scan reads every row's version.
        Index("ix_session_facet_embeddings_version", "embedding_version"),
    )


class SessionTopicRun(Base):
    """One KMeans fit. Immutable once complete."""

    __tablename__ = "session_topic_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    #: running | active | superseded | failed
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'running'"))
    algorithm: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'minibatch-kmeans'"))
    fit_mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'cold'"))
    k: Mapped[int | None] = mapped_column(Integer, nullable=True)
    n_conversations: Mapped[int | None] = mapped_column(Integer, nullable=True)
    random_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    n_init: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_model: Mapped[str | None] = mapped_column(String, nullable=True)
    #: A run whose embedding_version no longer matches the current constant is
    #: INVALID, not merely old: its centroids are points in the old vector
    #: space, so assigning a newly-embedded row against them is meaningless.
    embedding_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mean_distance: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_session_topic_runs_status", "status"),)


class SessionTopic(Base):
    """One leaf topic within a run. Increment 3 adds name/description here."""

    __tablename__ = "session_topics"

    run_id: Mapped[str] = mapped_column(
        String, ForeignKey("session_topic_runs.id", ondelete="CASCADE"), primary_key=True
    )
    #: 0 is reserved for the miscellaneous bucket (collapsed slivers).
    topic_id: Mapped[int] = mapped_column(Integer, primary_key=True)

    size: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Same 384-dim space as SessionFacetEmbedding.embedding, length-validated
    #: on the same rule.
    centroid: Mapped[list[float]] = mapped_column(ARRAY(REAL), nullable=False)
    mean_distance: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    medoid_source: Mapped[str | None] = mapped_column(String, nullable=True)
    medoid_thread_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The medoid's task_label. Increment 3 replaces this with a generated name.
    provisional_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_misc: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    node_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    match_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    match_cosine: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (Index("ix_session_topics_node", "node_id"),)


class SessionTopicAssignment(Base):
    """One conversation's placement within one run."""

    __tablename__ = "session_topic_assignments"

    run_id: Mapped[str] = mapped_column(
        String, ForeignKey("session_topic_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)

    topic_id: Mapped[int] = mapped_column(Integer, nullable=False)
    distance: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    #: fit | nearest_centroid — the share of the latter IS the drift metric.
    assigned_by: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'fit'"))
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        # Drill-through: every conversation in one topic of one run.
        Index("ix_session_topic_assignments_run_topic", "run_id", "topic_id"),
    )
