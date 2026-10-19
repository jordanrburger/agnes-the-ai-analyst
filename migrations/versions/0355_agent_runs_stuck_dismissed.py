"""agent runs: a stuck run can be dismissed without hiding how it ends

Revision ID: 0355_agent_runs_stuck_dismissed
Revises: 0354_agent_run_report
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0355_agent_runs_stuck_dismissed"
down_revision: str | Sequence[str] | None = "0354_agent_run_report"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("stuck_dismissed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_runs", sa.Column("stuck_dismissed_by", sa.String(), nullable=True))
    op.create_index(
        "ix_agent_runs_active_started",
        "agent_runs",
        ["started_at"],
        postgresql_where=sa.text("status IN ('queued', 'running') AND stuck_dismissed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_agent_runs_active_started", table_name="agent_runs")
    op.drop_column("agent_runs", "stuck_dismissed_by")
    op.drop_column("agent_runs", "stuck_dismissed_at")
