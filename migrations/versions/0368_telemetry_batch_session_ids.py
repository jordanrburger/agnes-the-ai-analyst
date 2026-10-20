from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0368_telemetry_batch_session_ids"
down_revision: str | Sequence[str] | None = "0367_private_batches_purged"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_telemetry_batches_session_ids"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_BUILD_SQL = (
    f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON telemetry_batches USING gin (session_ids) "
    "WHERE session_ids IS NOT NULL"
)

_ESTIMATED_ROWS = sa.text(
    "SELECT coalesce(sum(greatest(c.reltuples, 0)), 0)::bigint FROM pg_inherits i "
    "JOIN pg_class c ON c.oid = i.inhrelid WHERE i.inhparent = 'telemetry_batches'::regclass"
)


def upgrade() -> None:
    row_count = op.get_bind().execute(_ESTIMATED_ROWS).scalar() or 0
    op.add_column("telemetry_batches", sa.Column("session_ids", postgresql.ARRAY(sa.String()), nullable=True))
    if row_count <= _LARGE_TABLE_ROW_THRESHOLD:
        op.execute(sa.text(_BUILD_SQL))
        return
    logger.warning(
        "telemetry_batches has about %d rows (over the %d in-place-build threshold); skipping the session_ids "
        "index build during the startup migration so OTLP ingest is not blocked. Purging a private "
        "session's raw batches still works without it. Run this once, off-peak: %s;",
        row_count,
        _LARGE_TABLE_ROW_THRESHOLD,
        _BUILD_SQL,
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
    op.drop_column("telemetry_batches", "session_ids")
