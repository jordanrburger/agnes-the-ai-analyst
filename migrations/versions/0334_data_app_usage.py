"""data app usage telemetry

Postgres-only: an opt-in ``data_apps.usage_tracking`` switch (off by default)
and one aggregate row per app, UTC day and signed-in viewer, deleted with the app.

Revision ID: 0334_data_app_usage
Revises: 0333_data_app_deployment_notes
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0334_data_app_usage"
down_revision: str | None = "0333_data_app_deployment_notes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_apps",
        sa.Column("usage_tracking", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )
    op.create_table(
        "data_app_usage_days",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("opens", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["app_id"], ["data_apps.id"], name="fk_data_app_usage_days_app_id", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("app_id", "day", "user_id", name="pk_data_app_usage_days"),
    )


def downgrade() -> None:
    op.drop_table("data_app_usage_days")
    op.drop_column("data_apps", "usage_tracking")
