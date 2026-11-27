"""agent_schedules.home_session_id: the chat a default agent's schedule reports its runs into

Revision ID: 0681_agent_schedule_home_chat
Revises: 0680_workflow_run_history
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0681_agent_schedule_home_chat"
down_revision: str | Sequence[str] | None = "0680_workflow_run_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_schedules")}
    if "home_session_id" not in columns:
        op.add_column("agent_schedules", sa.Column("home_session_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_schedules", "home_session_id")
