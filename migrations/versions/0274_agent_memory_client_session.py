"""agent memory client session: which laptop session a note came from

Revision ID: 0274_agent_memory_client_session
Revises: 0273_memory_rechecks
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0274_agent_memory_client_session"
down_revision: str | Sequence[str] | None = "0273_memory_rechecks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_memories", sa.Column("client", sa.String(), nullable=True))
    op.add_column("agent_memories", sa.Column("client_session_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_memories", "client_session_id")
    op.drop_column("agent_memories", "client")
