from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0369_telemetry_batch_session_ids"
down_revision: str | Sequence[str] | None = "0368_private_batches_purged"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_telemetry_batches_session_refs"
_LARGE_TABLE_HEAP_BYTES = 1024**3
_BUILD_SQL = (
    f"CREATE INDEX IF NOT EXISTS {INDEX_NAME} ON telemetry_batches USING gin (session_refs) "
    "WHERE session_refs IS NOT NULL"
)

_HEAP_BYTES = sa.text(
    "SELECT coalesce(sum(pg_relation_size(i.inhrelid)), 0) FROM pg_inherits i "
    "WHERE i.inhparent = 'telemetry_batches'::regclass"
)


def upgrade() -> None:
    heap_bytes = op.get_bind().execute(_HEAP_BYTES).scalar() or 0
    op.add_column("telemetry_batches", sa.Column("session_refs", postgresql.ARRAY(sa.String()), nullable=True))
    if heap_bytes <= _LARGE_TABLE_HEAP_BYTES:
        op.execute(sa.text(_BUILD_SQL))
        return
    logger.warning(
        "telemetry_batches holds %d heap bytes (over the %d-byte in-place-build threshold); skipping the session_refs "
        "index build during the startup migration so OTLP ingest is not blocked. Purging a private "
        "session's raw batches still works without it. Run this once, off-peak: %s;",
        heap_bytes,
        _LARGE_TABLE_HEAP_BYTES,
        _BUILD_SQL,
    )


def downgrade() -> None:
    op.execute(sa.text(f"DROP INDEX IF EXISTS {INDEX_NAME}"))
    op.drop_column("telemetry_batches", "session_refs")
