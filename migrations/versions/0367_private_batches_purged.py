from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0367_private_batches_purged"
down_revision: str | Sequence[str] | None = "0366_agent_schedule_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("private_client_sessions", sa.Column("batches_purged_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("private_client_sessions", "batches_purged_at")
