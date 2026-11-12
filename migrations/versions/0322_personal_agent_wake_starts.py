"""personal agent wake starts

Revision ID: 0322_personal_agent_wake_starts
Revises: 0321_personal_agents
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0322_personal_agent_wake_starts"
down_revision: str | Sequence[str] | None = "0321_personal_agents"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "personal_agent_wake_starts" in existing:
        return
    op.create_table(
        "personal_agent_wake_starts",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch_id", sa.String(), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index(
        "ix_personal_agent_wake_starts_user_started", "personal_agent_wake_starts", ["user_id", "started_at"]
    )


def downgrade() -> None:
    op.drop_table("personal_agent_wake_starts")
