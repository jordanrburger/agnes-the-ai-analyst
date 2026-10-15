"""agents.memory_auto_notice_at: default agents save personal memory automatically

Revision ID: 0320_agents_memory_auto_default
Revises: 0319_session_probe_and_fit_mode
Create Date: 2026-10-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0320_agents_memory_auto_default"
down_revision: str | Sequence[str] | None = "0319_session_probe_and_fit_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("memory_auto_notice_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        "UPDATE agents SET memory_write_mode = 'auto', memory_auto_notice_at = now() "
        "WHERE is_default AND memory_write_mode = 'propose'"
    )


def downgrade() -> None:
    op.drop_column("agents", "memory_auto_notice_at")
