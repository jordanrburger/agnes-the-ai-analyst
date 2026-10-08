"""memory items with revisions and domains, and improvement proposals with evidence

Revision ID: 0228_memory_items_and_proposals
Revises: 0227_artifact_covers
Create Date: 2026-10-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0228_memory_items_and_proposals"
down_revision: str | None = "0227_artifact_covers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str, nullable: bool = False) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=None if nullable else sa.text("CURRENT_TIMESTAMP"),
        nullable=nullable,
    )


def upgrade() -> None:
    op.create_table(
        "memory_items",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column("current_revision", sa.Integer(), nullable=False),
        sa.Column("provenance", sa.String(), nullable=False),
        sa.Column("verification", sa.String(), server_default="unverified", nullable=False),
        sa.Column("legacy_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        _timestamp("retired_at", nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_memory_items_status", "memory_items", ["status"])
    op.create_table(
        "memory_item_revisions",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("statement", sa.Text(), nullable=False),
        sa.Column("entities", sa.JSON(), nullable=True),
        sa.Column("audience", sa.String(), server_default="all", nullable=False),
        sa.Column("domain_ids", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("proposal_id", sa.String(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("item_id", "revision", name="uq_memory_item_revisions_item_revision"),
    )
    op.create_table(
        "memory_item_domains",
        sa.Column("item_id", sa.String(), sa.ForeignKey("memory_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("domain_id", sa.String(), sa.ForeignKey("memory_domains.id", ondelete="CASCADE"), nullable=False),
        _timestamp("added_at"),
        sa.PrimaryKeyConstraint("item_id", "domain_id", name="pk_memory_item_domains"),
    )
    op.create_index("idx_memory_item_domains_domain", "memory_item_domains", ["domain_id"])
    op.create_table(
        "improvement_proposals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("target_kind", sa.String(), server_default="memory", nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("target_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("support_distinct_users", sa.Integer(), server_default="0", nullable=False),
        sa.Column("directive_findings", postgresql.JSONB(), nullable=True),
        sa.Column("policy_decision", sa.String(), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        _timestamp("decided_at", nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_improvement_proposals_status_created", "improvement_proposals", ["status", "created_at"])
    op.create_index("idx_improvement_proposals_target", "improvement_proposals", ["target_id"])
    op.create_table(
        "improvement_proposal_evidence",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column(
            "proposal_id",
            sa.String(),
            sa.ForeignKey("improvement_proposals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("evidence_kind", sa.String(), nullable=False),
        sa.Column("evidence_key", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=True),
        sa.Column("thread_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("signal_kind", sa.String(), nullable=True),
        sa.Column("statement", sa.Text(), server_default="", nullable=False),
        sa.Column("evidence_quote", sa.Text(), server_default="", nullable=False),
        _timestamp("conversation_end", nullable=True),
        sa.Column("legacy_item_id", sa.String(), nullable=True),
        _timestamp("created_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("proposal_id", "evidence_key", name="uq_improvement_proposal_evidence_key"),
    )
    op.create_index(
        "idx_improvement_proposal_evidence_thread", "improvement_proposal_evidence", ["source", "thread_id"]
    )


def downgrade() -> None:
    op.drop_index("idx_improvement_proposal_evidence_thread", table_name="improvement_proposal_evidence")
    op.drop_table("improvement_proposal_evidence")
    op.drop_index("idx_improvement_proposals_target", table_name="improvement_proposals")
    op.drop_index("idx_improvement_proposals_status_created", table_name="improvement_proposals")
    op.drop_table("improvement_proposals")
    op.drop_index("idx_memory_item_domains_domain", table_name="memory_item_domains")
    op.drop_table("memory_item_domains")
    op.drop_table("memory_item_revisions")
    op.drop_index("idx_memory_items_status", table_name="memory_items")
    op.drop_table("memory_items")
