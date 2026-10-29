"""usage_session_summary (started_at, session_file) index for the sessions listing's keyset cursor

Revision ID: 0435_usage_session_started_idx
Revises: 0434_agent_max_run_minutes
Create Date: 2026-10-29
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0435_usage_session_started_idx"
down_revision: str | Sequence[str] | None = "0434_agent_max_run_minutes"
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
