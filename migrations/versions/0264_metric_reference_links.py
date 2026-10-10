"""metric_reference_links and the reference columns of metric_approvals

Revision ID: 0264_metric_reference_links
Revises: 0263_certification_requests
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0264_metric_reference_links"
down_revision: str | Sequence[str] | None = "0263_certification_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "metric_reference_links",
        sa.Column("metric_id", sa.String(), nullable=False),
        sa.Column("certified_query_id", sa.String(), nullable=False),
        sa.Column("reference_request", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("reference_request_hash", sa.String(), nullable=False),
        sa.Column("certification_id", sa.String(), nullable=False),
        sa.Column("last_comparison", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("last_compared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("set_by", sa.String(), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("metric_id", name="pk_metric_reference_links"),
    )
    op.create_index("ix_metric_reference_links_certified_query_id", "metric_reference_links", ["certified_query_id"])
    op.add_column("metric_approvals", sa.Column("reference_certification_id", sa.String(), nullable=True))
    op.add_column("metric_approvals", sa.Column("reference_request_hash", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("metric_approvals", "reference_request_hash")
    op.drop_column("metric_approvals", "reference_certification_id")
    op.drop_index("ix_metric_reference_links_certified_query_id", table_name="metric_reference_links")
    op.drop_table("metric_reference_links")
