"""agent_schedules.timezone: optional IANA zone the cadence times are written in

Revision ID: 0365_agent_schedule_timezone
Revises: 0364_memory_open_question_groups
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0365_agent_schedule_timezone"
down_revision: str | Sequence[str] | None = "0364_memory_open_question_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("agent_schedules")}
    if "timezone" not in columns:
        op.add_column("agent_schedules", sa.Column("timezone", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_schedules", "timezone")
