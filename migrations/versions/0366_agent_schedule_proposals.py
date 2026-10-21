"""agent_schedule_proposals: recurring runs an agent proposed, inert until the owner confirms in a browser

Revision ID: 0366_agent_schedule_proposals
Revises: 0365_agent_schedule_timezone
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0366_agent_schedule_proposals"
down_revision: str | Sequence[str] | None = "0365_agent_schedule_timezone"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "agent_schedule_proposals" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "agent_schedule_proposals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("schedule", sa.String(), nullable=False),
        sa.Column("timezone", sa.String(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("schedule_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_agent_schedule_proposals"),
        sa.CheckConstraint(
            "status IN ('pending', 'created', 'declined', 'expired')", name="ck_agent_schedule_proposals_status"
        ),
    )
    op.create_index(
        "ix_agent_schedule_proposals_agent_owner",
        "agent_schedule_proposals",
        ["agent_id", "owner_user_id", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_agent_schedule_proposals_agent_owner", table_name="agent_schedule_proposals")
    op.drop_table("agent_schedule_proposals")
