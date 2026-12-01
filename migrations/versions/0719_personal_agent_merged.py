"""personal_agents.merged_agent_id: the Chief of Staff row merged into the person's default agent

Revision ID: 0719_personal_agent_merged
Revises: 0718_session_event_telemetry_row
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0719_personal_agent_merged"
down_revision: str | Sequence[str] | None = "0718_session_event_telemetry_row"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("personal_agents", sa.Column("merged_agent_id", sa.String(), nullable=True))
    op.create_index("idx_personal_agents_merged_agent", "personal_agents", ["merged_agent_id"])


def downgrade() -> None:
    op.drop_index("idx_personal_agents_merged_agent", table_name="personal_agents")
    op.drop_column("personal_agents", "merged_agent_id")
