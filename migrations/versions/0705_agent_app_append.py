"""data_app_agent_access.append_agent_ids and agent_schedule_proposals.tool_apps: the agents that may write to a data app's tables, and the apps a schedule's runs write to

Revision ID: 0705_agent_app_append
Revises: 0704_schedule_tool_grants
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0705_agent_app_append"
down_revision: str | Sequence[str] | None = "0704_schedule_tool_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("data_app_agent_access", sa.Column("append_agent_ids", postgresql.JSONB(), nullable=True))
    op.add_column("agent_schedule_proposals", sa.Column("tool_apps", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_schedule_proposals", "tool_apps")
    op.drop_column("data_app_agent_access", "append_agent_ids")
