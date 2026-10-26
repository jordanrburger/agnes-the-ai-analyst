"""agents.memory_auto_notice_at: default agents save personal memory automatically

Revision ID: 0324_agents_memory_auto_default
Revises: 0323_pa_rule_proposals
Create Date: 2026-10-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0324_agents_memory_auto_default"
down_revision: str | Sequence[str] | None = "0323_pa_rule_proposals"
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
