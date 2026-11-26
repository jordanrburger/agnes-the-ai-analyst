"""daily budget top-ups an admin gives one person for one UTC day

Revision ID: 0669_daily_budget_topups
Revises: 0668_issue_connector_thread_url
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0669_daily_budget_topups"
down_revision: str | Sequence[str] | None = "0668_issue_connector_thread_url"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "daily_budget_topups",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("amount_usd", sa.Numeric(12, 4), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("granted_by_user_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("amount_usd > 0", name="ck_daily_budget_topups_amount_positive"),
        sa.UniqueConstraint("user_id", "day", name="uq_daily_budget_topups_user_day"),
    )


def downgrade() -> None:
    op.drop_table("daily_budget_topups")
