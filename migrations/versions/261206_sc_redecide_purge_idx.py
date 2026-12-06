"""sc_redecide_purge_idx

Revision ID: 261206_sc_redecide_purge_idx
Revises: 261205_workflow_approvals_root
Create Date: 2026-12-06
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261206_sc_redecide_purge_idx"
down_revision: str | Sequence[str] | None = "261205_workflow_approvals_root"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_TABLE = "session_classification"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_INDEXES = {
    "ix_session_classification_actions": (
        "((versions ->> 'actions'), source, thread_id) WHERE purged_at IS NULL AND rated_at IS NOT NULL"
    ),
    "ix_session_classification_erase_due": (
        "(erase_due_at, thread_id) WHERE purged_at IS NULL AND erase_due_at IS NOT NULL"
    ),
}


def _build_sql(name: str, concurrently: bool) -> str:
    return f"CREATE INDEX{' CONCURRENTLY' if concurrently else ''} IF NOT EXISTS {name} ON {_TABLE} {_INDEXES[name]};"


def _large(bind: sa.Connection) -> bool:
    return bool(
        bind.execute(
            sa.text(f"SELECT EXISTS (SELECT 1 FROM {_TABLE} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
        ).scalar()
    )


def upgrade() -> None:
    large = False if op.get_context().as_sql else _large(op.get_bind())
    for name in _INDEXES:
        if not large:
            op.execute(sa.text(_build_sql(name, False)))
            continue
        logger.warning(
            "%s has over %d rows; skipping the index %s during the startup migration to avoid holding a share "
            "lock on a table under active write load. The session sensitivity rating and erase runs still work, "
            "reading the whole table on each run. Run this once, off-peak: %s If a cancelled attempt left the "
            "index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
            _TABLE,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            _build_sql(name, True),
            name,
        )


def downgrade() -> None:
    for name in reversed(_INDEXES):
        op.drop_index(name, table_name=_TABLE, if_exists=True)
