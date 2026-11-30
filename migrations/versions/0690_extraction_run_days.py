"""extraction_run_days: one summary row per day for pruned extraction runs

Revision ID: 0690_extraction_run_days
Revises: 0689_workflow_human_task_parts
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0690_extraction_run_days"
down_revision: str | Sequence[str] | None = "0689_workflow_human_task_parts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VIEW = "ops_extraction_runs_daily"

VIEW_DEFINITION = """
SELECT day, status, phase, CAST(SUM(runs) AS bigint) AS runs
FROM (
    SELECT CAST((started_at AT TIME ZONE 'UTC') AS date) AS day,
           agnes_ops_label(status) AS status,
           agnes_ops_label(phase) AS phase,
           count(*) AS runs
    FROM extraction_runs
    WHERE started_at >= agnes_ops_window_start()
    GROUP BY 1, 2, 3
    UNION ALL
    SELECT day,
           agnes_ops_label(status) AS status,
           agnes_ops_label(NULLIF(phase, '')) AS phase,
           SUM(runs) AS runs
    FROM extraction_run_days
    WHERE day >= CAST((agnes_ops_window_start() AT TIME ZONE 'UTC') AS date)
    GROUP BY 1, 2, 3
) AS merged
GROUP BY 1, 2, 3
"""


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        "extraction_run_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("connection_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("phase", sa.String(), server_default="", nullable=False),
        sa.Column("top_level", sa.Boolean(), nullable=False),
        sa.Column("runs", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("files_seen", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("files_done", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("estimated_cost_usd", sa.Numeric(14, 4), server_default="0", nullable=False),
        sa.PrimaryKeyConstraint("day", "connection_id", "status", "phase", "top_level"),
    )
    op.execute(f"CREATE OR REPLACE VIEW {VIEW} AS {VIEW_DEFINITION}")


def downgrade() -> None:
    original = dict(_module("0379_agnes_ops_views").VIEWS)[VIEW]
    op.execute(f"CREATE OR REPLACE VIEW {VIEW} AS {original}")
    op.drop_table("extraction_run_days")
