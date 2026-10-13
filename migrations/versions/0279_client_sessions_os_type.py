from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0279_client_sessions_os_type"
down_revision: str | None = "0278_retire_engagement_domain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_sessions", sa.Column("os_type", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("client_sessions", "os_type")
