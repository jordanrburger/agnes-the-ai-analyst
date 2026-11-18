"""Index the usage lookups by turn and by session id

Revision ID: 0584_usage_lookup_idx
Revises: 0583_tool_admin_read_only
Create Date: 2026-11-18
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0584_usage_lookup_idx"
down_revision: str | Sequence[str] | None = "0583_tool_admin_read_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_INDEXES = (
    ("idx_usage_turns_turn_uuid", "usage_turns", ("turn_uuid",)),
    ("idx_usage_session_session_id", "usage_session_summary", ("session_id",)),
)


def _large(table: str) -> bool:
    return bool(
        op.get_bind()
        .execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )


def upgrade() -> None:
    for name, table, columns in _INDEXES:
        if not _large(table):
            op.create_index(name, table, list(columns), if_not_exists=True)
            continue
        logger.warning(
            "%s has over %d rows; skipping the %s index during the startup migration. Usage processing and "
            "telemetry projection still work without it, but each lookup then reads every matching row of %s. "
            "Run this once, off-peak: CREATE INDEX CONCURRENTLY IF NOT EXISTS %s ON %s (%s); If a cancelled "
            "attempt left the index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            table,
            name,
            table,
            ", ".join(columns),
            name,
        )


def downgrade() -> None:
    for name, table, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name=table, if_exists=True)
