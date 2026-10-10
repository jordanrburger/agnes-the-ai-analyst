from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0258_metric_execution_policy"
down_revision: str | Sequence[str] | None = "0257_artifact_verified_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "metric_execution_policies",
        sa.Column("metric_id", sa.String(), nullable=False),
        sa.Column("refresh_on_open", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.PrimaryKeyConstraint("metric_id", name="pk_metric_execution_policies"),
    )


def downgrade() -> None:
    op.drop_table("metric_execution_policies")
