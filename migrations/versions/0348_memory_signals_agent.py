"""memory signals: an agent for agent lessons and agent declines; evidence keeps its agent

Revision ID: 0348_memory_signals_agent
Revises: 0347_memory_signals_personal
Create Date: 2026-10-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0348_memory_signals_agent"
down_revision: str | Sequence[str] | None = "0347_memory_signals_personal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_signals", sa.Column("agent_id", sa.String(), nullable=True))
    op.create_index(
        "uq_memory_signals_agent_capture",
        "memory_signals",
        ["agent_id", "source", "thread_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'agent_capture'"),
    )
    op.create_index(
        "uq_memory_signals_agent_decline",
        "memory_signals",
        ["agent_id", "content_hash"],
        unique=True,
        postgresql_where=sa.text("origin = 'agent_decline'"),
    )
    op.create_index(
        "idx_memory_signals_agent", "memory_signals", ["agent_id"], postgresql_where=sa.text("agent_id IS NOT NULL")
    )
    op.add_column("improvement_proposal_evidence", sa.Column("agent_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("improvement_proposal_evidence", "agent_id")
    op.drop_index("idx_memory_signals_agent", table_name="memory_signals")
    op.drop_index("uq_memory_signals_agent_decline", table_name="memory_signals")
    op.drop_index("uq_memory_signals_agent_capture", table_name="memory_signals")
    op.drop_column("memory_signals", "agent_id")
