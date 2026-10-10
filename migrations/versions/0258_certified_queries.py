"""certified_queries, their certifications and scheduled checks

Revision ID: 0258_certified_queries
Revises: 0257_artifact_verified_numbers
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0258_certified_queries"
down_revision: str | Sequence[str] | None = "0257_artifact_verified_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "certified_queries",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("slug", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("sql", sa.Text(), nullable=False),
        sa.Column("parameters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("metric_id", sa.String(), nullable=True),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("definition_hash", sa.String(), nullable=False),
        sa.Column("canon_version", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name="pk_certified_queries"),
    )
    op.create_index(
        "uq_certified_queries_slug_live",
        "certified_queries",
        ["slug"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index("ix_certified_queries_owner_user_id", "certified_queries", ["owner_user_id"])
    op.create_table(
        "certified_query_certifications",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("certified_query_id", sa.String(), nullable=False),
        sa.Column("definition_hash", sa.String(), nullable=False),
        sa.Column("reference_owner_user_id", sa.String(), nullable=False),
        sa.Column("reference_params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expected_result", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("tolerance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("certified_by", sa.String(), nullable=False),
        sa.Column(
            "certified_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("admin_override", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["certified_query_id"], ["certified_queries.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_certified_query_certifications"),
    )
    op.create_index(
        "ix_certified_query_certifications_query_certified_at",
        "certified_query_certifications",
        ["certified_query_id", "certified_at"],
    )
    op.create_table(
        "certified_query_checks",
        sa.Column("certification_id", sa.String(), nullable=False),
        sa.Column("last_check_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("detail", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint("status IN ('ok', 'mismatch', 'error')", name="ck_certified_query_checks_status"),
        sa.ForeignKeyConstraint(["certification_id"], ["certified_query_certifications.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("certification_id", name="pk_certified_query_checks"),
    )


def downgrade() -> None:
    op.drop_table("certified_query_checks")
    op.drop_index("ix_certified_query_certifications_query_certified_at", table_name="certified_query_certifications")
    op.drop_table("certified_query_certifications")
    op.drop_index("ix_certified_queries_owner_user_id", table_name="certified_queries")
    op.drop_index("uq_certified_queries_slug_live", table_name="certified_queries")
    op.drop_table("certified_queries")
