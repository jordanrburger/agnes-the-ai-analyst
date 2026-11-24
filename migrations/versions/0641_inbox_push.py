from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0641_inbox_push"
down_revision: str | None = "0640_drop_co_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_notifications_push_pending"
_PREDICATE = "push_state = 'pending'"
_LARGE_TABLE_ROW_THRESHOLD = 200_000
_CONCURRENT_BUILD_SQL = (
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON notifications (created_at, id) WHERE {_PREDICATE};"
)
_INVALID_DROP_SQL = f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME};"

_CLOSURE_FUNCTION = """
CREATE OR REPLACE FUNCTION push_inbox_note_closure() RETURNS trigger AS $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM push_deliveries d
        WHERE d.event_key IN (
            SELECT 'inbox:' || OLD.id || ':' || g
            FROM generate_series(GREATEST(1, OLD.push_generation - 20), OLD.push_generation) AS g
        )
    ) THEN
        INSERT INTO push_inbox_closures (notification_id, user_id, generation)
        VALUES (OLD.id, OLD.user_id, OLD.push_generation);
    END IF;
    RETURN NULL;
END;
$$ LANGUAGE plpgsql
"""
_OPEN_BEFORE = "OLD.push_generation > 0 AND OLD.read_at IS NULL AND OLD.resolved_at IS NULL"


def _is_large() -> bool:
    return bool(
        op.get_bind()
        .execute(sa.text("SELECT EXISTS (SELECT 1 FROM notifications OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )


def build_pending_index(large: bool) -> None:
    if not large:
        op.create_index(
            INDEX_NAME,
            "notifications",
            ["created_at", "id"],
            postgresql_where=sa.text(_PREDICATE),
            if_not_exists=True,
        )
        return
    logger.warning(
        "notifications has over %d rows; skipping the pending-push index during the startup migration. "
        "Inbox push notifications still work without it, through a sequential scan of notifications per drain. "
        "Run this once, off-peak: %s If a cancelled attempt left the index INVALID, run %s first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        _CONCURRENT_BUILD_SQL,
        _INVALID_DROP_SQL,
    )


def upgrade() -> None:
    large = _is_large()
    op.create_table(
        "push_inbox_closures",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("notification_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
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
    op.execute(sa.text(_CLOSURE_FUNCTION.replace(":", "\\:")))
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
    build_pending_index(large)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS push_inbox_deleted ON notifications")
    op.execute("DROP TRIGGER IF EXISTS push_inbox_closed ON notifications")
    op.execute("DROP FUNCTION IF EXISTS push_inbox_note_closure()")
    op.drop_table("push_inbox_closures")
    op.drop_column("push_deliveries", "generation")
    op.drop_column("push_deliveries", "notification_id")
    op.execute("DELETE FROM push_deliveries WHERE session_id IS NULL")
    op.alter_column("push_deliveries", "session_id", existing_type=sa.String(), nullable=False)
    op.drop_column("push_devices", "alert_level")
    op.drop_column("push_devices", "capabilities")
    op.drop_index(INDEX_NAME, table_name="notifications", if_exists=True)
    op.drop_column("notifications", "push_generation")
    op.drop_column("notifications", "push_state")
