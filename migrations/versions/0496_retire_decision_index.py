from __future__ import annotations

import logging

import sqlalchemy as sa
from alembic import op

revision = "0496_retire_decision_index"
down_revision = "0495_artifact_visits_reader"
branch_labels = None
depends_on = None

logger = logging.getLogger(__name__)

INDEX = "idx_improvement_proposals_retire_decision"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_DEFINITION = (
    "ON improvement_proposals ((payload ->> 'decision_id')) WHERE target_kind = 'memory' AND action = 'retire'"
)


def upgrade() -> None:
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
