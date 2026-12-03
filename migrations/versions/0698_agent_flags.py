"""agent flags: findings and actions an agent puts in front of a person or a group

Revision ID: 0698_agent_flags
Revises: 0701_app_menu_sections
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0698_agent_flags"
down_revision: str | Sequence[str] | None = "0701_app_menu_sections"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if not op.get_context().as_sql and sa.inspect(op.get_bind()).has_table("agent_flags"):
        return
    op.create_table(
        "agent_flags",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("flag_key", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("link", sa.Text(), nullable=True),
        sa.Column("document_number", sa.String(), nullable=True),
        sa.Column("report", sa.String(), nullable=True),
        sa.Column("line", sa.String(), nullable=True),
        sa.Column("recipient_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
        sa.Column("recipient_group_id", sa.String(), nullable=True),
        sa.Column("raised_for_user_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolution", sa.Text(), nullable=True),
        sa.Column("resolved_by_user_id", sa.String(), nullable=True),
        sa.UniqueConstraint("agent_id", "flag_key", name="uq_agent_flags_agent_key"),
        sa.CheckConstraint("kind IN ('finding', 'action')", name="ck_agent_flags_kind"),
        sa.CheckConstraint(
            "(recipient_user_id IS NULL) <> (recipient_group_id IS NULL)", name="ck_agent_flags_one_recipient"
        ),
    )
    op.create_index("ix_agent_flags_recipient_user", "agent_flags", ["recipient_user_id", "resolved_at"])
    op.create_index("ix_agent_flags_recipient_group", "agent_flags", ["recipient_group_id", "resolved_at"])
    op.create_index("ix_agent_flags_agent_open", "agent_flags", ["agent_id", "resolved_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_flags_agent_open", table_name="agent_flags")
    op.drop_index("ix_agent_flags_recipient_group", table_name="agent_flags")
    op.drop_index("ix_agent_flags_recipient_user", table_name="agent_flags")
    op.drop_table("agent_flags")
