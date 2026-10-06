from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0211_session_projection_cols"
down_revision: str | None = "0201_bigquery_enforcement_epoch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("usage_session_summary", sa.Column("origin", sa.String(), nullable=True))
    op.alter_column("usage_session_summary", "username", existing_type=sa.String(), nullable=True)
    op.add_column("usage_turns", sa.Column("agent", sa.String(), nullable=True))
    op.add_column("client_sessions", sa.Column("projected_revision", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("client_sessions", "projected_revision")
    op.drop_column("usage_turns", "agent")
    op.execute("DELETE FROM usage_session_summary WHERE username IS NULL")
    op.alter_column("usage_session_summary", "username", existing_type=sa.String(), nullable=False)
    op.drop_column("usage_session_summary", "origin")
