"""agent action policy: which MCP tools an agent template may call, and with which arguments

Revision ID: 0275_agent_action_policy
Revises: 0274_agent_memory_client_session
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0275_agent_action_policy"
down_revision: str | Sequence[str] | None = "0274_agent_memory_client_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_action_tools",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("tool_id", sa.String(), nullable=False),
        sa.Column(
            "arg_constraints",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("set_by", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("agent_id", "tool_id"),
    )


def downgrade() -> None:
    op.drop_table("agent_action_tools")
