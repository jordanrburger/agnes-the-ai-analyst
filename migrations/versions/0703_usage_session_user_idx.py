from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0703_usage_session_user_idx"
down_revision: str | Sequence[str] | None = "0702_activity_hot_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_INDEXES = {
    "idx_usage_session_user_started": ("usage_session_summary", "(user_id, started_at)"),
    "idx_usage_events_user_time_tool": ("usage_events", "(user_id, occurred_at) INCLUDE (tool_name)"),
}


def _build_sql(name: str, concurrently: bool) -> str:
    table, columns = _INDEXES[name]
    return f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} IF NOT EXISTS {name} ON {table} {columns};"


def deferred_indexes(bind: sa.Connection) -> set[str]:
    return {
        name
        for name, (table, _columns) in _INDEXES.items()
        if bind.execute(
            sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
        ).scalar()
    }


def upgrade() -> None:
    deferred = set() if op.get_context().as_sql else deferred_indexes(op.get_bind())
    for name, (table, _columns) in _INDEXES.items():
        if name not in deferred:
            op.execute(sa.text(_build_sql(name, False)))
            continue
        logger.warning(
            "%s has over %d rows; skipping the index %s during the startup migration to avoid holding a share "
            "lock on a table under active write load. Per-user activity reads still work, more slowly. Run this "
            "once, off-peak: %s If a cancelled attempt left the index INVALID, run DROP INDEX CONCURRENTLY IF "
            "EXISTS %s; first.",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            _build_sql(name, True),
            name,
        )


def downgrade() -> None:
    for name, (table, _columns) in reversed(_INDEXES.items()):
        op.drop_index(name, table_name=table, if_exists=True)
