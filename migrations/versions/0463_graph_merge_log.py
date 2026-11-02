"""graph_merge_log: durable undo for Knowledge Graph merges and separations

Revision ID: 0463_graph_merge_log
Revises: 0462_agent_settings_versions
Create Date: 2026-11-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0463_graph_merge_log"
down_revision: str | Sequence[str] | None = "0462_agent_settings_versions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "graph_merge_log",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("canonical_id", sa.String(), nullable=False),
        sa.Column("merged_id", sa.String(), nullable=False),
        sa.Column("node_type", sa.String(), nullable=False),
        sa.Column("snapshot", JSONB(), nullable=False),
        sa.Column("counts", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("applied_by", sa.String(), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("stats_rebuilt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("undone_by", sa.String(), nullable=True),
        sa.Column("restored_node_id", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("seq", name="uq_graph_merge_log_seq"),
        sa.CheckConstraint("kind IN ('merge', 'separate')", name="ck_graph_merge_log_kind"),
    )
    op.create_index("idx_graph_merge_log_canonical_id", "graph_merge_log", ["canonical_id"])
    op.create_index("idx_graph_merge_log_merged_id", "graph_merge_log", ["merged_id"])

    op.create_table(
        "graph_merge_retained_claims",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("merge_id", sa.String(), nullable=False),
        sa.Column("corpus_file_id", sa.String(), nullable=False),
        sa.Column("slot", sa.String(), nullable=False),
        sa.Column("claim", JSONB(), nullable=False),
        sa.ForeignKeyConstraint(["merge_id"], ["graph_merge_log.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["corpus_file_id"], ["corpus_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_graph_merge_retained_claims_merge_id", "graph_merge_retained_claims", ["merge_id"])
    op.create_index("idx_graph_merge_retained_claims_file_id", "graph_merge_retained_claims", ["corpus_file_id"])


def downgrade() -> None:
    op.drop_index("idx_graph_merge_retained_claims_file_id", table_name="graph_merge_retained_claims")
    op.drop_index("idx_graph_merge_retained_claims_merge_id", table_name="graph_merge_retained_claims")
    op.drop_table("graph_merge_retained_claims")
    op.drop_index("idx_graph_merge_log_merged_id", table_name="graph_merge_log")
    op.drop_index("idx_graph_merge_log_canonical_id", table_name="graph_merge_log")
    op.drop_table("graph_merge_log")
