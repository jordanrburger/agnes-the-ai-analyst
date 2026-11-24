"""package_access_requests

Revision ID: 0650_package_access_requests
Revises: 0649_ops_llm_user_daily_filter
Create Date: 2026-11-24
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0650_package_access_requests"
down_revision: str | Sequence[str] | None = "0649_ops_llm_user_daily_filter"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "package_access_requests",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("package_id", sa.String(), nullable=False),
        sa.Column("requested_by", sa.String(), nullable=False),
        sa.Column("tables", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("destination", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("receiver_request_id", sa.String(), nullable=True),
        sa.Column("status_url", sa.String(), nullable=True),
        sa.Column("decision_note", sa.String(), nullable=True),
        sa.Column("requested_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["package_id"], ["data_packages.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["requested_by"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_package_access_requests_reader", "package_access_requests", ["requested_by", "package_id"])
    op.create_index("idx_package_access_requests_receiver", "package_access_requests", ["receiver_request_id"])


def downgrade() -> None:
    op.drop_index("idx_package_access_requests_receiver", table_name="package_access_requests")
    op.drop_index("idx_package_access_requests_reader", table_name="package_access_requests")
    op.drop_table("package_access_requests")
