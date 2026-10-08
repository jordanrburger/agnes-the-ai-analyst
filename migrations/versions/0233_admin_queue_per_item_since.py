"""Admin queue notifications: per-queue cutoff for one-notification-per-item mode.

Revision ID: 0233_admin_queue_per_item_since
Revises: 0232_share_requests_owner_seen
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0233_admin_queue_per_item_since"
down_revision: str | Sequence[str] | None = "0232_share_requests_owner_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "admin_queue_notification_state",
        sa.Column("per_item_since", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("admin_queue_notification_state", "per_item_since")
