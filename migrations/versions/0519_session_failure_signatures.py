from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0519_session_failure_signatures"
down_revision: str | Sequence[str] | None = "0518_teams_threads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("failure_signatures", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "failure_signatures")
