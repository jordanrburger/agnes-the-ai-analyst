"""agent_schedules/agent_runs.home_session_id: the chat a default agent's scheduled runs report into

Revision ID: 0682_agent_schedule_home_chat
Revises: 0681_search_fp_no_endpoint
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0682_agent_schedule_home_chat"
down_revision: str | Sequence[str] | None = "0681_search_fp_no_endpoint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_TABLES = ("agent_schedules", "agent_runs")


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    for table in _TABLES:
        if "home_session_id" not in {c["name"] for c in inspector.get_columns(table)}:
            op.add_column(table, sa.Column("home_session_id", sa.String(), nullable=True))


def downgrade() -> None:
    for table in reversed(_TABLES):
        op.drop_column(table, "home_session_id")
