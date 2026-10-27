"""chat channels: personal guard rail library, guard rails per contribution, and a record of every tool call an agent made on a contribution

Revision ID: 0394_channel_guard_rails
Revises: 0393_agent_cred_payment_card
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0394_channel_guard_rails"
down_revision: str | Sequence[str] | None = "0393_agent_cred_payment_card"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_channel_guard_rails",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("enforce", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "idx_chat_channel_guard_rails_user",
        "chat_channel_guard_rails",
        ["user_id", "updated_at"],
        postgresql_where=sa.text("retired_at IS NULL"),
    )
    op.create_table(
        "chat_channel_contribution_guard_rails",
        sa.Column(
            "contribution_id",
            sa.String(),
            sa.ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("guard_rail_id", sa.String(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("enforce", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint("contribution_id", "position", name="pk_chat_channel_contribution_guard_rails"),
    )
    op.create_table(
        "chat_channel_tool_calls",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("contribution_id", sa.String(), nullable=True),
        sa.Column("contributor_user_id", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("arguments", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("guard_rails", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("blocked_by", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('done', 'blocked', 'error')", name="ck_chat_channel_tool_calls_status"),
    )
    op.create_index("idx_chat_channel_tool_calls_turn", "chat_channel_tool_calls", ["turn_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_chat_channel_tool_calls_turn", table_name="chat_channel_tool_calls")
    op.drop_table("chat_channel_tool_calls")
    op.drop_table("chat_channel_contribution_guard_rails")
    op.drop_index("idx_chat_channel_guard_rails_user", table_name="chat_channel_guard_rails")
    op.drop_table("chat_channel_guard_rails")
