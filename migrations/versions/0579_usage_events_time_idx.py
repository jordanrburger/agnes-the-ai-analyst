from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0579_usage_events_time_idx"
down_revision: str | Sequence[str] | None = "0578_identity_admin_notified"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "idx_usage_events_occurred_at"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_CONCURRENT_BUILD_SQL = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON usage_events (occurred_at);"
_INVALID_DROP_SQL = f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};"


def upgrade() -> None:
    large = (
        op.get_bind()
        .execute(sa.text("SELECT EXISTS (SELECT 1 FROM usage_events OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )
    if not large:
        op.create_index(INDEX_NAME, "usage_events", ["occurred_at"], if_not_exists=True)
        return
    logger.warning(
        "usage_events has over %d rows; skipping the occurred_at index during the startup migration. "
        "The telemetry KPI cards, facets and usage table still work without it, through a sequential scan of "
        "usage_events per read. Run this once, off-peak: %s If a cancelled attempt left the index INVALID, "
        "run %s first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        _CONCURRENT_BUILD_SQL,
        _INVALID_DROP_SQL,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="usage_events", if_exists=True)
