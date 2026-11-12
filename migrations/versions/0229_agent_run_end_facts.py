"""Agent runs: context compactions, bounded end detail and purge fence

Revision ID: 0229_agent_run_end_facts
Revises: 0228_memory_items_and_proposals
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0229_agent_run_end_facts"
down_revision: str | Sequence[str] | None = "0228_memory_items_and_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("compactions", sa.Integer(), nullable=True))
    op.add_column("agent_runs", sa.Column("end_detail", sa.JSON(), nullable=True))
    op.add_column("agent_runs", sa.Column("scrubbed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "scrubbed_at")
    op.drop_column("agent_runs", "end_detail")
    op.drop_column("agent_runs", "compactions")
