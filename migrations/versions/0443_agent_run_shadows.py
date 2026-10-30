"""agent_run_shadows: shadow runs of agent runs on other models, with their review and judge verdicts

Revision ID: 0443_agent_run_shadows
Revises: 0442_issue_released_keys
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0443_agent_run_shadows"
down_revision: str | Sequence[str] | None = "0442_issue_released_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_run_shadows",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("comparison_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("origin", sa.String(), nullable=True),
        sa.Column("real_model", sa.String(), nullable=False),
        sa.Column("real_llm_calls", sa.Integer(), nullable=False),
        sa.Column("real_tool_calls", sa.Integer(), nullable=False),
        sa.Column("real_input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("real_output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("real_cache_read_tokens", sa.BigInteger(), nullable=False),
        sa.Column("real_cache_creation_tokens", sa.BigInteger(), nullable=False),
        sa.Column("real_cost_usd", sa.Float(), nullable=True),
        sa.Column("real_duration_ms", sa.Integer(), nullable=False),
        sa.Column("arm", sa.String(), nullable=False),
        sa.Column("executor_model", sa.String(), nullable=False),
        sa.Column("reviewer_model", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("stop_reason", sa.String(), nullable=True),
        sa.Column("llm_calls", sa.Integer(), nullable=False),
        sa.Column("tool_calls", sa.Integer(), nullable=False),
        sa.Column("write_attempts", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_creation_tokens", sa.BigInteger(), nullable=False),
        sa.Column("executor_cost_usd", sa.Float(), nullable=False),
        sa.Column("review_cost_usd", sa.Float(), nullable=False),
        sa.Column("judge_cost_usd", sa.Float(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("review_duration_ms", sa.Integer(), nullable=False),
        sa.Column("reviews", sa.Integer(), nullable=False),
        sa.Column("revised", sa.Boolean(), nullable=False),
        sa.Column(
            "review_verdicts",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("judge_model", sa.String(), nullable=True),
        sa.Column("judge_verdict", sa.String(), nullable=True),
        sa.Column("judge_reasons", sa.Text(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('completed', 'stopped', 'failed')", name="ck_agent_run_shadows_status"),
        sa.CheckConstraint(
            "judge_verdict IS NULL OR judge_verdict IN "
            "('same', 'both_supported', 'real_better', 'shadow_better', 'neither')",
            name="ck_agent_run_shadows_judge_verdict",
        ),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_agent_run_shadows_created", "agent_run_shadows", ["created_at"])
    op.create_index("idx_agent_run_shadows_agent_created", "agent_run_shadows", ["agent_id", "created_at"])
    op.create_index("idx_agent_run_shadows_turn", "agent_run_shadows", ["turn_id"])
    op.create_index("idx_agent_run_shadows_session", "agent_run_shadows", ["session_id"])


def downgrade() -> None:
    op.drop_index("idx_agent_run_shadows_session", table_name="agent_run_shadows")
    op.drop_index("idx_agent_run_shadows_turn", table_name="agent_run_shadows")
    op.drop_index("idx_agent_run_shadows_agent_created", table_name="agent_run_shadows")
    op.drop_index("idx_agent_run_shadows_created", table_name="agent_run_shadows")
    op.drop_table("agent_run_shadows")
