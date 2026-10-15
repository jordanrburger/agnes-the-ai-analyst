from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0328_pa_digest_defaults"
down_revision: str | Sequence[str] | None = "0327_personal_agent_budget_mark"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "personal_agent_settings", "digest_local_time", existing_type=sa.String(), nullable=True, server_default=None
    )
    op.execute("UPDATE personal_agent_settings SET digest_local_time = NULL WHERE digest_local_time = '08:00'")


def downgrade() -> None:
    op.execute("UPDATE personal_agent_settings SET digest_local_time = '08:00' WHERE digest_local_time IS NULL")
    op.alter_column(
        "personal_agent_settings",
        "digest_local_time",
        existing_type=sa.String(),
        nullable=False,
        server_default=sa.text("'08:00'"),
    )
