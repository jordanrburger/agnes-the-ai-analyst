from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0545_jobs_finished_idx"
down_revision: str | Sequence[str] | None = "0544_semantic_dataset_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "idx_jobs_finished"
_PREDICATE = "status IN ('done', 'failed')"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_CONCURRENT_BUILD_SQL = (
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON jobs (finished_at) WHERE {_PREDICATE};"
)
_INVALID_DROP_SQL = f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};"


def upgrade() -> None:
    large = (
        op.get_bind()
        .execute(sa.text("SELECT EXISTS (SELECT 1 FROM jobs OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )
    if not large:
        op.create_index(INDEX_NAME, "jobs", ["finished_at"], postgresql_where=sa.text(_PREDICATE), if_not_exists=True)
        return
    logger.warning(
        "jobs has over %d rows; skipping the finished_at index during the startup migration. The jobs-prune "
        "job still works without it, through a sequential scan of jobs per batch. Run this once, off-peak: %s "
        "If a cancelled attempt left the index INVALID, run %s first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        _CONCURRENT_BUILD_SQL,
        _INVALID_DROP_SQL,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="jobs", if_exists=True)
