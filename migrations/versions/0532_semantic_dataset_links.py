"""semantic_dataset_links: admin-set links from semantic model datasets to registered tables

Revision ID: 0532_semantic_dataset_links
Revises: 0531_workflow_run_error_code
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0532_semantic_dataset_links"
down_revision: str | Sequence[str] | None = "0531_workflow_run_error_code"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _timestamp(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "semantic_dataset_links",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("model_id", sa.String(), nullable=False),
        sa.Column("dataset_name", sa.String(), nullable=False),
        sa.Column("table_id", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=True),
        _timestamp("created_at"),
        _timestamp("updated_at"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_semantic_dataset_links_model_dataset",
        "semantic_dataset_links",
        ["model_id", sa.text("lower(dataset_name)")],
        unique=True,
    )
    op.create_index("idx_semantic_dataset_links_table", "semantic_dataset_links", ["table_id"])


def downgrade() -> None:
    op.drop_index("idx_semantic_dataset_links_table", table_name="semantic_dataset_links")
    op.drop_index("uq_semantic_dataset_links_model_dataset", table_name="semantic_dataset_links")
    op.drop_table("semantic_dataset_links")
