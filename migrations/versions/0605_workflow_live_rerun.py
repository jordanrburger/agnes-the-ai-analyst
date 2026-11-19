"""A failed live workflow run can be run again from its failed step

Revision ID: 0605_workflow_live_rerun
Revises: 0604_session_sensitivity_answers
Create Date: 2026-11-17
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0605_workflow_live_rerun"
down_revision: str | Sequence[str] | None = "0604_session_sensitivity_answers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "uq_workflow_runs_rerun_of"
_PREDICATE = "rerun_of_run_id IS NOT NULL"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_CONCURRENT_BUILD_SQL = (
    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON workflow_runs (rerun_of_run_id) "
    f"WHERE {_PREDICATE};"
)
_INVALID_DROP_SQL = f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};"


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("rerun_of_run_id", sa.String(), nullable=True))
    op.create_foreign_key(
        "fk_workflow_runs_rerun_of",
        "workflow_runs",
        "workflow_runs",
        ["rerun_of_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_workflow_runs_rerun_live",
        "workflow_runs",
        "rerun_of_run_id IS NULL OR (mode = 'live' AND trigger_kind = 'rerun' AND parent_run_id IS NULL)",
    )
    large = (
        op.get_bind()
        .execute(sa.text("SELECT EXISTS (SELECT 1 FROM workflow_runs OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )
    if not large:
        op.create_index(
            INDEX_NAME,
            "workflow_runs",
            ["rerun_of_run_id"],
            unique=True,
            postgresql_where=sa.text(_PREDICATE),
            if_not_exists=True,
        )
        return
    logger.warning(
        "workflow_runs has over %d rows; skipping the unique rerun index during the startup migration. A second "
        "rerun of the same run is still refused under the source run's lock. Run this once, off-peak: %s "
        "If a cancelled attempt left the index INVALID, run %s first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        _CONCURRENT_BUILD_SQL,
        _INVALID_DROP_SQL,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="workflow_runs", if_exists=True)
    op.execute("DELETE FROM workflow_runs WHERE rerun_of_run_id IS NOT NULL")
    op.drop_constraint("ck_workflow_runs_rerun_live", "workflow_runs", type_="check")
    op.drop_constraint("fk_workflow_runs_rerun_of", "workflow_runs", type_="foreignkey")
    op.drop_column("workflow_runs", "rerun_of_run_id")
