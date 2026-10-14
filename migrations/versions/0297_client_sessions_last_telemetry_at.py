from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0297_client_sessions_last_telemetry_at"
down_revision: str | None = "0296_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_sessions", sa.Column("last_telemetry_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("update client_sessions set last_telemetry_at = last_received_at where has_telemetry")


def downgrade() -> None:
    op.drop_column("client_sessions", "last_telemetry_at")
