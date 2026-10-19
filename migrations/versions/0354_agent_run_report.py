"""agent_runs: the run's own report of what it found (kind and headline)

Revision ID: 0354_agent_run_report
Revises: 0353_channel_msg_mentions
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0354_agent_run_report"
down_revision: str | Sequence[str] | None = "0353_channel_msg_mentions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("report_kind", sa.String(), nullable=True))
    op.add_column("agent_runs", sa.Column("headline", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_agent_runs_report_kind",
        "agent_runs",
        "report_kind IS NULL OR report_kind IN ('none', 'findings', 'question', 'problem')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_agent_runs_report_kind", "agent_runs", type_="check")
    op.drop_column("agent_runs", "headline")
    op.drop_column("agent_runs", "report_kind")
