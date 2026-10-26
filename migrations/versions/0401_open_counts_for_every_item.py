from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0401_open_counts_for_every_item"
down_revision: str | Sequence[str] | None = "0400_issue_external_key_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifact_reads",
        sa.Column("named", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "data_app_usage_days",
        sa.Column("named_opens", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.add_column(
        "data_app_usage_days",
        sa.Column("named_last_opened_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("UPDATE data_app_usage_days SET named_opens = opens, named_last_opened_at = last_opened_at")


def downgrade() -> None:
    op.drop_column("data_app_usage_days", "named_last_opened_at")
    op.drop_column("data_app_usage_days", "named_opens")
    op.drop_column("artifact_reads", "named")
