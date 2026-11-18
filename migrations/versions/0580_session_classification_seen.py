from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0580_session_classification_seen"
down_revision: str | Sequence[str] | None = "0579_session_sensitivity_ratings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_ATTENTION_INDEX = "ix_session_classification_attention"
_ATTENTION = "content_seen_at IS NULL OR status = 'error'"
_INDEXES = (
    ("ix_client_sessions_last_received", "client_sessions", "last_received_at"),
    ("ix_usage_session_summary_session_id", "usage_session_summary", "session_id"),
    ("ix_chat_sessions_last_message", "chat_sessions", "last_message_at"),
)


def _large(table: str) -> bool:
    return bool(
        op.get_bind()
        .execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )


def upgrade() -> None:
    op.add_column("session_classification", sa.Column("content_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("session_classification", sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        _ATTENTION_INDEX,
        "session_classification",
        ["source", "thread_id"],
        postgresql_where=sa.text(_ATTENTION),
    )
    for name, table, column in _INDEXES:
        if not _large(table):
            op.create_index(name, table, [column], if_not_exists=True)
            continue
        logger.warning(
            "%s has over %d rows; skipping the %s index during the startup migration. Session sensitivity "
            "rating still works without it, through a sequential scan per run. Run this once, off-peak: "
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS %s ON %s (%s);",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            name,
            table,
            column,
        )


def downgrade() -> None:
    for name, table, _ in _INDEXES:
        op.drop_index(name, table_name=table, if_exists=True)
    op.drop_index(_ATTENTION_INDEX, table_name="session_classification")
    op.drop_column("session_classification", "attempted_at")
    op.drop_column("session_classification", "content_seen_at")
