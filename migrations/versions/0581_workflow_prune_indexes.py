"""Index the workflow run references that the run prune's cascade follows

Revision ID: 0581_workflow_prune_indexes
Revises: 0580_workflow_test_snapshots
Create Date: 2026-11-18
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0581_workflow_prune_indexes"
down_revision: str | Sequence[str] | None = "0580_workflow_test_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_INDEXES = (
    ("ix_workflow_runs_seeded_from", "workflow_runs", "seeded_from_run_id"),
    ("ix_workflow_runs_replayed_from", "workflow_runs", "replayed_from_run_id"),
    ("ix_workflow_invocations_step_run", "workflow_invocations", "step_run_id"),
)


def _large(table: str) -> bool:
    return bool(
        op.get_bind()
        .execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )


def upgrade() -> None:
    for name, table, column in _INDEXES:
        predicate = f"{column} IS NOT NULL"
        if not _large(table):
            op.create_index(name, table, [column], postgresql_where=sa.text(predicate), if_not_exists=True)
            continue
        logger.warning(
            "%s has over %d rows; skipping the %s index during the startup migration. The workflow run prune "
            "still works without it, but each deleted run then scans %s once. Run this once, off-peak: "
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS %s ON %s (%s) WHERE %s; If a cancelled attempt left the "
            "index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            table,
            name,
            table,
            column,
            predicate,
            name,
        )


def downgrade() -> None:
    for name, table, _column in reversed(_INDEXES):
        op.drop_index(name, table_name=table, if_exists=True)
