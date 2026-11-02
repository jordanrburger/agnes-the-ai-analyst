from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0436_usage_session_started_idx"
down_revision: str | Sequence[str] | None = "0435_ops_memory_cost_columns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "idx_usage_session_started_file",
        "usage_session_summary",
        ["started_at", "session_file"],
        if_not_exists=True,
    )


def downgrade() -> None:
    op.drop_index("idx_usage_session_started_file", table_name="usage_session_summary", if_exists=True)
