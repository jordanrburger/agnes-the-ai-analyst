"""agents.runtime: where an agent's unattended runs execute, workspace or tools

Revision ID: 0402_agents_runtime
Revises: 0401_open_counts_for_every_item
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0402_agents_runtime"
down_revision: str | Sequence[str] | None = "0401_open_counts_for_every_item"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("runtime", sa.String(), server_default=sa.text("'workspace'"), nullable=False))
    op.create_check_constraint("ck_agents_runtime", "agents", "runtime IN ('workspace', 'tools')")


def downgrade() -> None:
    op.drop_constraint("ck_agents_runtime", "agents", type_="check")
    op.drop_column("agents", "runtime")
