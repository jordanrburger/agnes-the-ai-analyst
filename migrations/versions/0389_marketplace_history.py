from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0389_marketplace_history"
down_revision = "0388_marketplace_first_sync"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "marketplace_registry", sa.Column("contribution_history_started_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "marketplace_plugin_history",
        sa.Column("marketplace_id", sa.String(), primary_key=True),
        sa.Column("name", sa.String(), primary_key=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.String(), nullable=True),
        sa.Column("author_name", sa.String(), nullable=True),
    )
    op.create_table(
        "marketplace_plugin_version_events",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("marketplace_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.String(), nullable=False),
    )
    op.create_index(
        "idx_marketplace_plugin_version_events_occurred_at", "marketplace_plugin_version_events", ["occurred_at"]
    )


def downgrade() -> None:
    op.drop_index("idx_marketplace_plugin_version_events_occurred_at", table_name="marketplace_plugin_version_events")
    op.drop_table("marketplace_plugin_version_events")
    op.drop_table("marketplace_plugin_history")
    op.drop_column("marketplace_registry", "contribution_history_started_at")
