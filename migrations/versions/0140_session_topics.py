"""session topics — embeddings, runs, topics and assignments.

Increment 2 of ``docs/superpowers/specs/2026-09-16-session-analysis-
clustering-design.md``. Four tables land together because they are one
feature's storage and are meaningless apart; ``0029_collections_v82.py`` sets
the precedent for a multi-table revision.

PG-ONLY (A3 PG-first ratchet): Alembic-only, with no matching
``_vN_to_v(N+1)`` step in ``src/db.py`` and no DuckDB repository siblings.

Revision ID: 0140_session_topics
Revises: 0139_comment_uploads_pending
Create Date: 2026-09-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0140_session_topics"
down_revision: str | None = "0139_comment_uploads_pending"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    existing = set(insp.get_table_names())

    if "session_facet_embeddings" not in existing:
        op.create_table(
            "session_facet_embeddings",
            sa.Column("source", sa.String(), primary_key=True),
            sa.Column("thread_id", sa.String(), primary_key=True),
            sa.Column("text_sha256", sa.String(), nullable=False),
            sa.Column("embedding_version", sa.Integer(), nullable=False),
            sa.Column("embedding", ARRAY(sa.REAL()), nullable=False),
            sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(
                ["source", "thread_id"],
                ["session_facets.source", "session_facets.thread_id"],
                ondelete="CASCADE",
            ),
        )
        op.create_index("ix_session_facet_embeddings_version", "session_facet_embeddings", ["embedding_version"])

    if "session_topic_runs" not in existing:
        op.create_table(
            "session_topic_runs",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'running'")),
            sa.Column("algorithm", sa.String(), nullable=False, server_default=sa.text("'minibatch-kmeans'")),
            sa.Column("k", sa.Integer(), nullable=True),
            sa.Column("n_conversations", sa.Integer(), nullable=True),
            sa.Column("random_seed", sa.Integer(), nullable=True),
            sa.Column("n_init", sa.Integer(), nullable=True),
            sa.Column("embedding_model", sa.String(), nullable=True),
            sa.Column("embedding_version", sa.Integer(), nullable=True),
            sa.Column("mean_distance", sa.Float(), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
        )
        op.create_index("ix_session_topic_runs_status", "session_topic_runs", ["status"])

    if "session_topics" not in existing:
        op.create_table(
            "session_topics",
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("session_topic_runs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("topic_id", sa.Integer(), primary_key=True),
            sa.Column("size", sa.Integer(), nullable=False),
            sa.Column("centroid", ARRAY(sa.REAL()), nullable=False),
            sa.Column("mean_distance", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("medoid_source", sa.String(), nullable=True),
            sa.Column("medoid_thread_id", sa.String(), nullable=True),
            sa.Column("provisional_name", sa.Text(), nullable=True),
            sa.Column("is_misc", sa.Boolean(), nullable=False, server_default=sa.false()),
        )

    if "session_topic_assignments" not in existing:
        op.create_table(
            "session_topic_assignments",
            sa.Column(
                "run_id",
                sa.String(),
                sa.ForeignKey("session_topic_runs.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("source", sa.String(), primary_key=True),
            sa.Column("thread_id", sa.String(), primary_key=True),
            sa.Column("topic_id", sa.Integer(), nullable=False),
            sa.Column("distance", sa.Float(), nullable=False, server_default=sa.text("0")),
            sa.Column("assigned_by", sa.String(), nullable=False, server_default=sa.text("'fit'")),
            sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index(
            "ix_session_topic_assignments_run_topic",
            "session_topic_assignments",
            ["run_id", "topic_id"],
        )


def downgrade() -> None:
    op.drop_table("session_topic_assignments")
    op.drop_table("session_topics")
    op.drop_table("session_topic_runs")
    op.drop_table("session_facet_embeddings")
