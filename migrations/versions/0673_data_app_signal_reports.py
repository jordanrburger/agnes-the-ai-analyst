from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0673_data_app_signal_reports"
down_revision = "0672_data_app_signals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_app_signal_reports",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("via", sa.String(), server_default="publish", nullable=False),
        sa.PrimaryKeyConstraint("app_id"),
    )


def downgrade() -> None:
    op.drop_table("data_app_signal_reports")
