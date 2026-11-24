from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0641_inbox_push"
down_revision: str | None = "0640_drop_co_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("push_state", sa.String(), nullable=True))
    op.add_column(
        "notifications", sa.Column("push_generation", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )
    op.create_index(
        "ix_notifications_push_pending",
        "notifications",
        ["created_at", "id"],
        postgresql_where=sa.text("push_state = 'pending'"),
    )
    op.add_column(
        "push_devices",
        sa.Column("capabilities", sa.ARRAY(sa.String()), nullable=False, server_default=sa.text("'{}'")),
    )
    op.add_column(
        "push_devices",
        sa.Column("alert_level", sa.String(), nullable=False, server_default=sa.text("'everything'")),
    )
    op.alter_column("push_deliveries", "session_id", existing_type=sa.String(), nullable=True)
    op.add_column("push_deliveries", sa.Column("notification_id", sa.String(), nullable=True))
    op.add_column("push_deliveries", sa.Column("generation", sa.Integer(), nullable=True))
    op.create_index(
        "ix_push_deliveries_inbox_sent",
        "push_deliveries",
        ["sent_at"],
        postgresql_where=sa.text("kind = 'inbox' AND status = 'sent'"),
    )
    op.create_index(
        "ix_push_deliveries_notification_device",
        "push_deliveries",
        ["notification_id", "device_id"],
        postgresql_where=sa.text("notification_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_push_deliveries_notification_device", table_name="push_deliveries")
    op.drop_index("ix_push_deliveries_inbox_sent", table_name="push_deliveries")
    op.drop_column("push_deliveries", "generation")
    op.drop_column("push_deliveries", "notification_id")
    op.execute("DELETE FROM push_deliveries WHERE session_id IS NULL")
    op.alter_column("push_deliveries", "session_id", existing_type=sa.String(), nullable=False)
    op.drop_column("push_devices", "alert_level")
    op.drop_column("push_devices", "capabilities")
    op.drop_index("ix_notifications_push_pending", table_name="notifications")
    op.drop_column("notifications", "push_generation")
    op.drop_column("notifications", "push_state")
