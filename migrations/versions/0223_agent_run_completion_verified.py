"""Agent runs: record when a run closed on verified completion

Revision ID: 0223_agent_run_completion_verified
Revises: 0222_agent_scope_plugin_ids
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0223_agent_run_completion_verified"
down_revision: str | Sequence[str] | None = "0222_agent_scope_plugin_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("completion_verified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_runs", "completion_verified_at")
