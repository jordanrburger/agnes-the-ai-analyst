from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "0719_conflict_items_index"
down_revision = "0718_session_event_telemetry_row"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

INDEX = "idx_improvement_proposals_conflict_items"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_DEFINITION = "ON improvement_proposals USING gin ((payload -> 'conflict_item_ids')) WHERE target_kind = 'memory'"


def upgrade() -> None:
    if op.get_context().as_sql:
        op.execute(f"CREATE INDEX IF NOT EXISTS {INDEX} {_DEFINITION}")
        return
    bind = op.get_bind()
    large = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM improvement_proposals OFFSET :n)"),
        {"n": _LARGE_TABLE_ROW_THRESHOLD},
    ).scalar()
    if large:
        logger.warning(
            "improvement_proposals has over %d rows; skipping %s during the startup migration. "
            "Run off-peak: CREATE INDEX CONCURRENTLY IF NOT EXISTS %s %s;",
            _LARGE_TABLE_ROW_THRESHOLD,
            INDEX,
            INDEX,
            _DEFINITION,
        )
        return
    bind.execute(sa.text(f"CREATE INDEX IF NOT EXISTS {INDEX} {_DEFINITION}"))


def downgrade() -> None:
    op.execute(f"DROP INDEX IF EXISTS {INDEX}")
