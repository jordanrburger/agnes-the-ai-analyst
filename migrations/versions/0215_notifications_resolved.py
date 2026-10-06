from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0215_notifications_resolved"
down_revision: str | None = "0214_mcp_source_member_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_index("idx_notifications_user_unread", table_name="notifications")
    op.create_index(
        "idx_notifications_user_unread",
        "notifications",
        ["user_id"],
        postgresql_where=sa.text("read_at IS NULL AND resolved_at IS NULL"),
    )
    op.create_index("idx_notifications_event_key", "notifications", ["event_key"])


def downgrade() -> None:
    op.drop_index("idx_notifications_event_key", table_name="notifications")
    op.drop_index("idx_notifications_user_unread", table_name="notifications")
    op.create_index(
        "idx_notifications_user_unread",
        "notifications",
        ["user_id"],
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.drop_column("notifications", "resolved_at")
