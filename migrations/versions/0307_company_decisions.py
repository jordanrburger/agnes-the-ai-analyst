"""company decisions: the decision log of binding organizational decisions

Revision ID: 0307_company_decisions
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0307_company_decisions"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "company_decisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("domain_id", sa.String(), sa.ForeignKey("memory_domains.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("decided_by_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("decided_by_name", sa.Text(), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_by", sa.String(), nullable=True),
        sa.Column("reject_note", sa.Text(), nullable=True),
        sa.Column(
            "supersedes_id", sa.String(), sa.ForeignKey("company_decisions.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("superseded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("retired_by", sa.String(), nullable=True),
        sa.Column("retire_reason", sa.Text(), nullable=True),
        sa.Column("review_by", sa.Date(), nullable=True),
        sa.Column("reaffirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reaffirmed_by", sa.String(), nullable=True),
        sa.Column("request_id", sa.String(), nullable=True),
        sa.Column("question_key", sa.Text(), nullable=True),
        sa.Column("source_refs", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'retired', 'rejected')",
            name="ck_company_decisions_status",
        ),
    )
    op.create_index("ix_company_decisions_domain_status", "company_decisions", ["domain_id", "status"])
    op.create_index("ix_company_decisions_question_key", "company_decisions", ["question_key"])
    op.create_index(
        "uq_company_decisions_one_successor",
        "company_decisions",
        ["supersedes_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_id IS NOT NULL AND status <> 'rejected'"),
    )


def downgrade() -> None:
    op.drop_index("uq_company_decisions_one_successor", table_name="company_decisions")
    op.drop_index("ix_company_decisions_question_key", table_name="company_decisions")
    op.drop_index("ix_company_decisions_domain_status", table_name="company_decisions")
    op.drop_table("company_decisions")
