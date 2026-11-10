"""data_app_path_usage_days

Revision ID: 0520_data_app_path_usage_days
Revises: 0519_session_failure_signatures
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0520_data_app_path_usage_days"
down_revision: str | Sequence[str] | None = "0519_session_failure_signatures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_app_path_usage_days",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("opens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("named_opens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("named_last_opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["app_id"], ["data_apps.id"], name="fk_data_app_path_usage_days_app_id", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("app_id", "day", "user_id", "path"),
    )
    op.create_index("ix_data_app_path_usage_days_app_path", "data_app_path_usage_days", ["app_id", "path"])


def downgrade() -> None:
    op.drop_table("data_app_path_usage_days")
