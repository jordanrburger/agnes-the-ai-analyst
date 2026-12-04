from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0703_activity_hot_indexes"
down_revision: str | Sequence[str] | None = "0702_chunks_missing_embed_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_audit_log_user_ts"

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_COLUMNS = ("user_id", "timestamp DESC", "id DESC")

_CONCURRENT_BUILD_SQL = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON audit_log ({', '.join(_COLUMNS)});"


def deferred_indexes(bind: sa.Connection) -> set[str]:
    large = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM audit_log OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
    ).scalar()
    return {INDEX_NAME} if large else set()


def upgrade() -> None:
    if op.get_context().as_sql or INDEX_NAME not in deferred_indexes(op.get_bind()):
        op.execute(sa.text(_CONCURRENT_BUILD_SQL.replace(" CONCURRENTLY", "")))
        return
    logger.warning(
        "audit_log has over %d rows; skipping the index %s during the startup migration to avoid holding a share "
        "lock on a table under active write load. Per-user activity reads still work, more slowly. Run this once, "
        "off-peak: %s If a cancelled attempt left the index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        INDEX_NAME,
        _CONCURRENT_BUILD_SQL,
        INDEX_NAME,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="audit_log", if_exists=True)
