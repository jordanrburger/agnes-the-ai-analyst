"""agents.graph_mode: per-agent knowledge graph access, all or none

Revision ID: 0297_agents_graph_mode
Revises: 0296_memory_signal_consumption
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0297_agents_graph_mode"
down_revision: str | Sequence[str] | None = "0296_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("graph_mode", sa.String(), server_default=sa.text("'all'"), nullable=False))
    op.create_check_constraint("ck_agents_graph_mode", "agents", "graph_mode IN ('all', 'none')")


def downgrade() -> None:
    op.drop_constraint("ck_agents_graph_mode", "agents", type_="check")
    op.drop_column("agents", "graph_mode")
