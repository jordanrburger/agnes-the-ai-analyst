from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0262_metric_filter_policy"
down_revision: str | Sequence[str] | None = "0261_metric_execution_policy"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "metric_execution_policies",
        sa.Column(
            "filterable_dimensions",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
    )
    op.add_column(
        "metric_execution_policies",
        sa.Column("reader_time_range", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )


def downgrade() -> None:
    op.drop_column("metric_execution_policies", "reader_time_range")
    op.drop_column("metric_execution_policies", "filterable_dimensions")
