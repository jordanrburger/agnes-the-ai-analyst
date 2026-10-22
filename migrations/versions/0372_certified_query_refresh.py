from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0372_certified_query_refresh"
down_revision: str | Sequence[str] | None = "0371_llm_calls_personal_opaque"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "certified_queries",
        sa.Column("refresh_on_open", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
    )


def downgrade() -> None:
    op.drop_column("certified_queries", "refresh_on_open")
