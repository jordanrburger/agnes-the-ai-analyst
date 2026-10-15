"""personal agent: bounded undecided wakes per batch, unpin the personal agent model

Revision ID: 0327_pa_undecided_wakes
Revises: 0326_session_failure_issues
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0327_pa_undecided_wakes"
down_revision: str | Sequence[str] | None = "0326_session_failure_issues"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _columns(table: str) -> set[str]:
    return {column["name"] for column in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade() -> None:
    if "undecided_wakes" not in _columns("personal_agent_batches"):
        op.add_column(
            "personal_agent_batches",
            sa.Column("undecided_wakes", sa.Integer(), nullable=False, server_default=sa.text("0")),
        )
    op.execute(
        "UPDATE agents SET model = NULL "
        "WHERE model = 'claude-haiku-5-5' AND id IN (SELECT agent_id FROM personal_agents)"
    )


def downgrade() -> None:
    op.drop_column("personal_agent_batches", "undecided_wakes")
