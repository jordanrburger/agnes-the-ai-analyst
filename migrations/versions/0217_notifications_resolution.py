from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0217_notifications_resolution"
down_revision: str | None = "0216_admin_queue_notify_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("resolution", sa.Text(), nullable=True))
    op.create_index(
        "idx_notifications_target",
        "notifications",
        ["kind", "target_type", "target_id"],
        postgresql_where=sa.text("resolved_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_notifications_target", table_name="notifications")
    op.drop_column("notifications", "resolution")
