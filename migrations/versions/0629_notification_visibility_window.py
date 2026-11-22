"""Inbox items carry an optional window in which they are shown.

Revision ID: 0629_notification_visibility_window
Revises: 0628_decision_idempotency
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0629_notification_visibility_window"
down_revision: str | None = "0628_decision_idempotency"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("visible_after", sa.DateTime(timezone=True), nullable=True))
    op.add_column("notifications", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("notifications", "expires_at")
    op.drop_column("notifications", "visible_after")
