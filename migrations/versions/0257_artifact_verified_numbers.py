from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0257_artifact_verified_numbers"
down_revision: str | Sequence[str] | None = "0256_semantic_annotations"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifact_data_snapshots", sa.Column("result_id", sa.String(), nullable=True))
    op.add_column("artifact_data_snapshots", sa.Column("evidence", JSONB(), nullable=True))
    op.add_column("artifact_versions", sa.Column("queries_metrics", JSONB(), nullable=True))
    op.create_table(
        "artifact_metric_usage",
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("query_name", sa.String(), nullable=False),
        sa.Column("metric_id", sa.String(), nullable=False),
        sa.Column("approval_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("artifact_id", "query_name", name="pk_artifact_metric_usage"),
    )
    op.create_index("ix_artifact_metric_usage_metric_id", "artifact_metric_usage", ["metric_id"])


def downgrade() -> None:
    op.drop_index("ix_artifact_metric_usage_metric_id", table_name="artifact_metric_usage")
    op.drop_table("artifact_metric_usage")
    op.drop_column("artifact_versions", "queries_metrics")
    op.drop_column("artifact_data_snapshots", "evidence")
    op.drop_column("artifact_data_snapshots", "result_id")
