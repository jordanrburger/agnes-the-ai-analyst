"""agent settings changes: changes made from chat, applied with an undo or proposed for the owner

Revision ID: 0503_agent_settings_changes
Revises: 0502_issue_external_resolved_by
Create Date: 2026-11-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0503_agent_settings_changes"
down_revision: str | Sequence[str] | None = "0502_issue_external_resolved_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_settings_changes",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("critical", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("patch", JSONB(), nullable=False),
        sa.Column("before", JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_user_id", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('applying', 'applied', 'pending', 'declined', 'undone', 'failed')",
            name="ck_agent_settings_changes_status",
        ),
        sa.CheckConstraint("origin IN ('person', 'agent')", name="ck_agent_settings_changes_origin"),
    )
    op.create_index("ix_agent_settings_changes_agent", "agent_settings_changes", ["agent_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_agent_settings_changes_agent", table_name="agent_settings_changes")
    op.drop_table("agent_settings_changes")
