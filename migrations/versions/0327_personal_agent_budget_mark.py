"""personal agent: month of the last budget-exhausted notice

Revision ID: 0327_personal_agent_budget_mark
Revises: 0326_session_failure_issues
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0327_personal_agent_budget_mark"
down_revision: str | Sequence[str] | None = "0326_session_failure_issues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("personal_agents")}
    if "budget_notice_period" not in columns:
        op.add_column("personal_agents", sa.Column("budget_notice_period", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("personal_agents", "budget_notice_period")
