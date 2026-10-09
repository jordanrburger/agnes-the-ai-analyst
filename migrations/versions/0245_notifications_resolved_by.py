"""Inbox: remember who resolved a notification so their own view can say "by you".

Revision ID: 0245_notifications_resolved_by
Revises: 0244_admin_queue_backlog
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0245_notifications_resolved_by"
down_revision: str | Sequence[str] | None = "0244_admin_queue_backlog"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("resolved_by", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("notifications", "resolved_by")
