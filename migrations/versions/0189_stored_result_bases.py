"""stored service results record the BigQuery tables they were built from

Revision ID: 0189_stored_result_bases
Revises: 0188_merge_agent_wallet
Create Date: 2026-10-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0189_stored_result_bases"
down_revision: str | Sequence[str] | None = "0188_merge_agent_wallet"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifact_data_snapshots", sa.Column("source_bases", JSONB(), nullable=True))
    op.create_table(
        "materialized_result_bases",
        sa.Column(
            "table_id",
            sa.String(),
            sa.ForeignKey("table_registry.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("source_bases", JSONB(), nullable=True),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )


def downgrade() -> None:
    op.drop_table("materialized_result_bases")
    op.drop_column("artifact_data_snapshots", "source_bases")
