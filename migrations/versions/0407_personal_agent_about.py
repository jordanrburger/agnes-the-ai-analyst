"""personal agents: the About section a person writes for their Chief of Staff

Revision ID: 0407_personal_agent_about
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0407_personal_agent_about"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("personal_agents", sa.Column("about", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("personal_agents", "about")
