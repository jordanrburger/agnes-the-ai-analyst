"""certification requests on semantic_feedback, with occurrences and votes

Revision ID: 0265_certification_requests
Revises: 0264_memory_external_signals
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0265_certification_requests"
down_revision: str | Sequence[str] | None = "0264_memory_external_signals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "semantic_feedback", sa.Column("kind", sa.String(), server_default=sa.text("'issue'"), nullable=False)
    )
    op.add_column("semantic_feedback", sa.Column("certified_query_id", sa.String(), nullable=True))
    op.add_column("semantic_feedback", sa.Column("proposed_metric_description", sa.Text(), nullable=True))
    op.add_column("semantic_feedback", sa.Column("example_expected_value", sa.String(length=500), nullable=True))
    op.add_column("semantic_feedback", sa.Column("requester_user_id", sa.String(), nullable=True))
    op.add_column("semantic_feedback", sa.Column("normalized_key", sa.String(), nullable=True))
    op.add_column("semantic_feedback", sa.Column("resolution_kind", sa.String(), nullable=True))
    op.add_column("semantic_feedback", sa.Column("resolution_ref", sa.String(), nullable=True))
    op.create_foreign_key(
        "fk_semantic_feedback_requester_user_id_users",
        "semantic_feedback",
        "users",
        ["requester_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "uq_semantic_feedback_open_certification_key",
        "semantic_feedback",
        ["normalized_key"],
        unique=True,
        postgresql_where=sa.text("kind = 'certification_request' AND status <> 'resolved'"),
    )
    op.create_table(
        "semantic_feedback_occurrences",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("feedback_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=True),
        sa.Column("query_name", sa.String(), nullable=True),
        sa.Column("result_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["feedback_id"], ["semantic_feedback.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_semantic_feedback_occurrences"),
    )
    op.create_index("ix_semantic_feedback_occurrences_feedback_id", "semantic_feedback_occurrences", ["feedback_id"])
    op.create_table(
        "semantic_feedback_votes",
        sa.Column("feedback_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["feedback_id"], ["semantic_feedback.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("feedback_id", "user_id", name="pk_semantic_feedback_votes"),
    )


def downgrade() -> None:
    op.drop_table("semantic_feedback_votes")
    op.drop_index("ix_semantic_feedback_occurrences_feedback_id", table_name="semantic_feedback_occurrences")
    op.drop_table("semantic_feedback_occurrences")
    op.drop_index("uq_semantic_feedback_open_certification_key", table_name="semantic_feedback")
    op.drop_constraint("fk_semantic_feedback_requester_user_id_users", "semantic_feedback", type_="foreignkey")
    for column in (
        "resolution_ref",
        "resolution_kind",
        "normalized_key",
        "requester_user_id",
        "example_expected_value",
        "proposed_metric_description",
        "certified_query_id",
        "kind",
    ):
        op.drop_column("semantic_feedback", column)
