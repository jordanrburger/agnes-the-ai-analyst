from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0408_session_events_ref_idx"
down_revision: str | Sequence[str] | None = "0407_memory_item_retired_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

PARENT_INDEX = "ix_client_session_events_ref"
_COLUMNS = "(session_id, ref) WHERE ref IS NOT NULL"
_LARGE_PARTITION_ROW_THRESHOLD = 1_000_000


def _partitions(bind) -> list[tuple[str, str]]:
    return [
        (row[0], row[1])
        for row in bind.execute(
            sa.text(
                "SELECT n.nspname, c.relname FROM pg_inherits i JOIN pg_class c ON c.oid = i.inhrelid "
                "JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE i.inhparent = 'client_session_events'::regclass ORDER BY 2"
            )
        ).all()
    ]


def _qualified(bind, schema: str, name: str) -> str:
    quote = bind.dialect.identifier_preparer.quote
    return f"{quote(schema)}.{quote(name)}"


def _index_state(bind, qualified_name: str) -> tuple[bool, bool] | None:
    row = bind.execute(
        sa.text(
            "SELECT x.indisvalid, EXISTS (SELECT 1 FROM pg_inherits h WHERE h.inhrelid = x.indexrelid "
            "AND h.inhparent = to_regclass(:parent)) FROM pg_index x WHERE x.indexrelid = to_regclass(:name)"
        ),
        {"name": qualified_name, "parent": PARENT_INDEX},
    ).first()
    return (bool(row[0]), bool(row[1])) if row else None


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {PARENT_INDEX} ON ONLY client_session_events {_COLUMNS}"))
    deferred: list[tuple[str, str]] = []
    for schema, partition in _partitions(bind):
        table = _qualified(bind, schema, partition)
        child_name = f"{partition}_session_id_ref_idx"
        child = _qualified(bind, schema, child_name)
        state = _index_state(bind, child)
        if state is None:
            large = bind.execute(
                sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"),
                {"n": _LARGE_PARTITION_ROW_THRESHOLD},
            ).scalar()
            if large:
                deferred.append((table, child))
                continue
            quoted_child_name = bind.dialect.identifier_preparer.quote(child_name)
            bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {quoted_child_name} ON {table} {_COLUMNS}"))
            state = (True, False)
        valid, attached = state
        if not valid:
            deferred.append((table, child))
            continue
        if not attached:
            bind.execute(sa.text(f"ALTER INDEX {PARENT_INDEX} ATTACH PARTITION {child}"))
    for table, child in deferred:
        logger.warning(
            "client_session_events partition %s has over %d rows; skipping its ref index during the startup "
            "migration. The per-batch anchor update scans every event of a session there until it exists. "
            "Run off-peak: DROP INDEX CONCURRENTLY IF EXISTS %s; CREATE INDEX CONCURRENTLY IF NOT EXISTS %s "
            "ON %s %s; ALTER INDEX %s ATTACH PARTITION %s;",
            table,
            _LARGE_PARTITION_ROW_THRESHOLD,
            child,
            child.rsplit(".", 1)[-1],
            table,
            _COLUMNS,
            PARENT_INDEX,
            child,
        )


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {PARENT_INDEX}")
