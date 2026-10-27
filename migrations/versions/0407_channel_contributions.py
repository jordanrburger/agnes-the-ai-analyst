"""chat channels: contributed context mode, members' contributions with provenance, channel context policy, blocks and uses

Revision ID: 0407_channel_contributions
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0407_channel_contributions"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "mcp_connection",
    "skill",
    "plugin",
    "data_package",
    "table",
    "collection",
    "file",
    "memory_note",
    "instructions",
)
STATUSES = ("pending", "active", "withdrawn", "removed", "blocked", "rejected")


def _in(values: Sequence[str]) -> str:
    return ", ".join(f"'{v}'" for v in values)


def upgrade() -> None:
    op.add_column(
        "chat_channels",
        sa.Column("context_mode", sa.String(), server_default=sa.text("'floor'"), nullable=False),
    )
    op.create_check_constraint(
        "ck_chat_channels_context_mode", "chat_channels", "context_mode IN ('floor', 'contributed')"
    )
    op.create_table(
        "chat_channel_context_policy",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("allowed_kinds", JSONB(), nullable=True),
        sa.Column("contributors", sa.String(), server_default=sa.text("'members'"), nullable=False),
        sa.Column("approval_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("updated_by_user_id", sa.String(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("contributors IN ('members', 'managers')", name="ck_chat_channel_context_policy_who"),
    )
    op.create_table(
        "chat_channel_contributions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("options", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("contributed_by_user_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("status_reason", sa.String(), nullable=True),
        sa.Column("status_changed_by_user_id", sa.String(), nullable=True),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(f"kind IN ({_in(KINDS)})", name="ck_chat_channel_contributions_kind"),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name="ck_chat_channel_contributions_status"),
    )
    op.create_index(
        "idx_chat_channel_contributions_channel", "chat_channel_contributions", ["channel_id", "status", "created_at"]
    )
    op.create_index(
        "idx_chat_channel_contributions_contributor",
        "chat_channel_contributions",
        ["contributed_by_user_id"],
        postgresql_where=sa.text("status IN ('pending', 'active')"),
    )
    op.create_index(
        "uq_chat_channel_contributions_live_ref",
        "chat_channel_contributions",
        ["channel_id", "kind", "ref_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'active') AND ref_id IS NOT NULL"),
    )
    op.create_table(
        "chat_channel_context_blocks",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ref_id", sa.String(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("blocked_by_user_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "kind", "ref_id", name="pk_chat_channel_context_blocks"),
    )
    op.create_table(
        "chat_channel_contribution_uses",
        sa.Column(
            "contribution_id",
            sa.String(),
            sa.ForeignKey("chat_channel_contributions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("uses", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("first_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("contribution_id", "turn_id", name="pk_chat_channel_contribution_uses"),
    )
    op.create_index("idx_chat_channel_contribution_uses_turn", "chat_channel_contribution_uses", ["turn_id"])


def downgrade() -> None:
    op.drop_index("idx_chat_channel_contribution_uses_turn", table_name="chat_channel_contribution_uses")
    op.drop_table("chat_channel_contribution_uses")
    op.drop_table("chat_channel_context_blocks")
    op.drop_index("uq_chat_channel_contributions_live_ref", table_name="chat_channel_contributions")
    op.drop_index("idx_chat_channel_contributions_contributor", table_name="chat_channel_contributions")
    op.drop_index("idx_chat_channel_contributions_channel", table_name="chat_channel_contributions")
    op.drop_table("chat_channel_contributions")
    op.drop_table("chat_channel_context_policy")
    op.drop_constraint("ck_chat_channels_context_mode", "chat_channels", type_="check")
    op.drop_column("chat_channels", "context_mode")
