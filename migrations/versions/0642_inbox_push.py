from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0642_inbox_push"
down_revision: str | None = "0641_chat_card_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 200_000
_INDEXES = (
    ("ix_notifications_push_pending", "notifications", ("created_at", "id"), "push_state = 'pending'"),
    (
        "ix_push_deliveries_notification",
        "push_deliveries",
        ("notification_id", "device_id"),
        "notification_id IS NOT NULL",
    ),
    ("ix_push_deliveries_unsummarized", "push_deliveries", ("expires_at", "device_id"), "summarized = false"),
)


def concurrent_build_sql(name: str, table: str, columns: Sequence[str], predicate: str) -> str:
    return f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({', '.join(columns)}) WHERE {predicate};"


_CLOSURE_FUNCTION = """
CREATE OR REPLACE FUNCTION push_inbox_note_closure() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM push_deliveries d WHERE d.notification_id = OLD.id
    ) THEN
        INSERT INTO push_inbox_closures (notification_id, user_id) VALUES (OLD.id, OLD.user_id);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""
_OPEN_BEFORE = "OLD.push_generation > 0 AND OLD.read_at IS NULL AND OLD.resolved_at IS NULL"


def _is_large(bind: sa.Connection, table: str) -> bool:
    return bool(
        bind.execute(
            sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
        ).scalar()
    )


def deferred_indexes(bind: sa.Connection) -> set[str]:
    large = {table: _is_large(bind, table) for table in {index[1] for index in _INDEXES}}
    return {name for name, table, _columns, _predicate in _INDEXES if large[table]}


def build_indexes(deferred: set[str]) -> None:
    for name, table, columns, predicate in _INDEXES:
        if name not in deferred:
            op.create_index(name, table, list(columns), postgresql_where=sa.text(predicate), if_not_exists=True)
            continue
        logger.warning(
            "%s has over %d rows; skipping the index %s during the startup migration. Inbox push notifications "
            "still work without it, through a sequential scan of %s. Run this once, off-peak: %s If a cancelled "
            "attempt left the index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            table,
            concurrent_build_sql(name, table, columns, predicate),
            name,
        )


def upgrade() -> None:
    deferred = deferred_indexes(op.get_bind())
    op.create_table(
        "push_inbox_closures",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("notification_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column(
            "not_before", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_push_inbox_closures_due", "push_inbox_closures", ["not_before", "id"])
    op.add_column(
        "push_devices",
        sa.Column("capabilities", sa.ARRAY(sa.String()), nullable=False, server_default=sa.text("'{}'")),
    )
    op.add_column(
        "push_devices",
        sa.Column("alert_level", sa.String(), nullable=False, server_default=sa.text("'everything'")),
    )
    op.alter_column("push_deliveries", "session_id", existing_type=sa.String(), nullable=True)
    op.add_column("push_deliveries", sa.Column("notification_id", sa.String(), nullable=True))
    op.add_column("push_deliveries", sa.Column("generation", sa.Integer(), nullable=True))
    op.add_column("push_deliveries", sa.Column("summarized", sa.Boolean(), nullable=True))
    op.execute(_CLOSURE_FUNCTION)
    op.add_column("notifications", sa.Column("push_state", sa.String(), nullable=True))
    op.add_column(
        "notifications", sa.Column("push_generation", sa.Integer(), nullable=False, server_default=sa.text("0"))
    )
    op.execute(
        "CREATE TRIGGER push_inbox_closed AFTER UPDATE OF read_at, resolved_at ON notifications FOR EACH ROW "
        f"WHEN ({_OPEN_BEFORE} AND (NEW.read_at IS NOT NULL OR NEW.resolved_at IS NOT NULL)) "
        "EXECUTE FUNCTION push_inbox_note_closure()"
    )
    op.execute(
        "CREATE TRIGGER push_inbox_deleted AFTER DELETE ON notifications FOR EACH ROW "
        f"WHEN ({_OPEN_BEFORE}) EXECUTE FUNCTION push_inbox_note_closure()"
    )
    build_indexes(deferred)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS push_inbox_deleted ON notifications")
    op.execute("DROP TRIGGER IF EXISTS push_inbox_closed ON notifications")
    op.execute("DROP FUNCTION IF EXISTS push_inbox_note_closure()")
    op.drop_table("push_inbox_closures")
    for name, table, _columns, _predicate in _INDEXES:
        op.drop_index(name, table_name=table, if_exists=True)
    op.drop_column("push_deliveries", "summarized")
    op.drop_column("push_deliveries", "generation")
    op.drop_column("push_deliveries", "notification_id")
    op.execute("DELETE FROM push_deliveries WHERE session_id IS NULL")
    op.alter_column("push_deliveries", "session_id", existing_type=sa.String(), nullable=False)
    op.drop_column("push_devices", "alert_level")
    op.drop_column("push_devices", "capabilities")
    op.drop_column("notifications", "push_generation")
    op.drop_column("notifications", "push_state")
