"""Index session events by session and ref for the per-batch anchor update

Revision ID: 0407_session_events_ref_idx
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-27
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0407_session_events_ref_idx"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

PARENT_INDEX = "ix_client_session_events_ref"
_COLUMNS = "(session_id, ref) WHERE ref IS NOT NULL"
_LARGE_PARTITION_ROW_THRESHOLD = 1_000_000


def _child_index(partition: str) -> str:
    return f"{partition}_session_id_ref_idx"


def _partitions(bind) -> list[str]:
    return [
        row[0]
        for row in bind.execute(
            sa.text(
                "SELECT c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "WHERE i.inhparent = 'client_session_events'::regclass ORDER BY 1"
            )
        ).all()
    ]


def _index_state(bind, name: str) -> tuple[bool, bool] | None:
    row = bind.execute(
        sa.text(
            "SELECT x.indisvalid, EXISTS (SELECT 1 FROM pg_inherits h WHERE h.inhrelid = x.indexrelid "
            "AND h.inhparent = to_regclass(:parent)) FROM pg_index x WHERE x.indexrelid = to_regclass(:name)"
        ),
        {"name": name, "parent": PARENT_INDEX},
    ).first()
    return (bool(row[0]), bool(row[1])) if row else None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {PARENT_INDEX} ON ONLY client_session_events {_COLUMNS}"))
    deferred: list[str] = []
    for partition in _partitions(bind):
        child = _child_index(partition)
        state = _index_state(bind, child)
        if state is None:
            large = bind.execute(
                sa.text(f"SELECT EXISTS (SELECT 1 FROM {partition} OFFSET :n)"),
                {"n": _LARGE_PARTITION_ROW_THRESHOLD},
            ).scalar()
            if large:
                deferred.append(partition)
                continue
            bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {child} ON {partition} {_COLUMNS}"))
            state = (True, False)
        valid, attached = state
        if not valid:
            deferred.append(partition)
            continue
        if not attached:
            bind.execute(sa.text(f"ALTER INDEX {PARENT_INDEX} ATTACH PARTITION {child}"))
    for partition in deferred:
        child = _child_index(partition)
        logger.warning(
            "client_session_events partition %s has over %d rows; skipping its ref index during the startup "
            "migration. The per-batch anchor update scans every event of a session there until it exists. "
            "Run off-peak: DROP INDEX CONCURRENTLY IF EXISTS %s; CREATE INDEX CONCURRENTLY IF NOT EXISTS %s "
            "ON %s %s; ALTER INDEX %s ATTACH PARTITION %s;",
            partition,
            _LARGE_PARTITION_ROW_THRESHOLD,
            child,
            child,
            partition,
            _COLUMNS,
            PARENT_INDEX,
            child,
        )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {PARENT_INDEX}")
