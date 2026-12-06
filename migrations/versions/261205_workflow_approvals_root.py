"""workflow_approvals_root

Revision ID: 261205_workflow_approvals_root
Revises: 261203_sc_history_owner, 261203_wf_task_escalation, 261204_knowledge_import_verify, 261204_usage_days, 261204_web_events
Create Date: 2026-12-05
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261205_workflow_approvals_root"
down_revision: str | Sequence[str] | None = (
    "261203_sc_history_owner",
    "261203_wf_task_escalation",
    "261204_knowledge_import_verify",
    "261204_usage_days",
    "261204_web_events",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_workflow_approvals_root"
TABLE = "workflow_approvals"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000


def _build_sql(concurrently: bool) -> str:
    return f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} IF NOT EXISTS {INDEX_NAME} ON {TABLE} (root_run_id);"


def deferred_indexes(bind: sa.Connection) -> set[str]:
    large = bind.execute(
        sa.text(f"SELECT EXISTS (SELECT 1 FROM {TABLE} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
    ).scalar()
    return {INDEX_NAME} if large else set()


def upgrade() -> None:
    deferred = set() if op.get_context().as_sql else deferred_indexes(op.get_bind())
    if INDEX_NAME not in deferred:
        op.execute(sa.text(_build_sql(False)))
        return
    logger.warning(
        "%s has over %d rows; skipping the index %s during the startup migration to avoid holding a share lock on "
        "a table under active write load. Rejection reasons and a run's approval decisions still load, more "
        "slowly. Run this once, off-peak: %s If a cancelled attempt left the index INVALID, run DROP INDEX "
        "CONCURRENTLY IF EXISTS %s; first.",
        TABLE,
        _LARGE_TABLE_ROW_THRESHOLD,
        INDEX_NAME,
        _build_sql(True),
        INDEX_NAME,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name=TABLE, if_exists=True)
