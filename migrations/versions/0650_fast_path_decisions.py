from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0650_fast_path_decisions"
down_revision = "0649_ops_llm_user_daily_filter"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "fast_path_decisions",
        sa.Column("source", sa.String(), primary_key=True, nullable=False),
        sa.Column("thread_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("turn_index", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("cutoff", sa.Float(), nullable=True),
        sa.Column("catch_target", sa.Float(), nullable=True),
        sa.Column("flagged", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("skipped_reason", sa.String(), nullable=True),
        sa.Column("head_version", sa.String(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("analysed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("analysis_status", sa.String(), nullable=True),
        sa.Column("fast_signals", postgresql.JSONB(), nullable=True),
        sa.Column("improved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("proposal_ids", postgresql.JSONB(), nullable=True),
    )
    op.create_index("ix_fast_path_decisions_decided", "fast_path_decisions", ["decided_at"])


def downgrade() -> None:
    op.drop_index("ix_fast_path_decisions_decided", table_name="fast_path_decisions")
    op.drop_table("fast_path_decisions")
