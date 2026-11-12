"""Inbox: when each user last looked at the Inbox, separate from what they have read.

Revision ID: 0247_notification_inbox_seen
Revises: 0246_notifications_resolved_by
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0247_notification_inbox_seen"
down_revision: str | Sequence[str] | None = "0246_notifications_resolved_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_inbox_seen",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )


def downgrade() -> None:
    op.drop_table("notification_inbox_seen")
