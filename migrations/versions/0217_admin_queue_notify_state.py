from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0217_admin_queue_notify_state"
down_revision: str | None = "0216_notifications_resolved"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "admin_queue_notification_state",
        sa.Column("queue_key", sa.String(), primary_key=True),
        sa.Column("last_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.execute(
        "UPDATE notifications SET resolved_at = now() WHERE kind = 'corporate_memory_pending' AND resolved_at IS NULL"
    )


def downgrade() -> None:
    op.drop_table("admin_queue_notification_state")
