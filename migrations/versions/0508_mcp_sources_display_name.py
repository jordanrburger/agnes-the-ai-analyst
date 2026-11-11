from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0508_mcp_sources_display_name"
down_revision: str | Sequence[str] | None = "0507_teams_identities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mcp_sources", sa.Column("display_name", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("mcp_sources", "display_name")
