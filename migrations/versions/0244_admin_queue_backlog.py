"""Admin queue notifications: the set of items summarised as backlog at rollout.

Revision ID: 0244_admin_queue_backlog
Revises: 0243_admin_queue_per_item_since
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0244_admin_queue_backlog"
down_revision: str | Sequence[str] | None = "0243_admin_queue_per_item_since"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_queue_backlog",
        sa.Column("queue_key", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("queue_key", "item_id"),
    )


def downgrade() -> None:
    op.drop_table("admin_queue_backlog")
