"""usage_turn_days: per-day rollup of usage_turns for the activity reads.

Revision ID: 0393_usage_turn_days
Revises: 0392_marketplace_history_owner
Create Date: 2026-10-22
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0393_usage_turn_days"
down_revision: str | Sequence[str] | None = "0392_marketplace_history_owner"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_IN_PLACE_BACKFILL_ROW_THRESHOLD = 5_000_000
_BACKFILL_COMMAND = "python scripts/backfill_usage_turn_days.py"


def upgrade() -> None:
    op.create_table(
        "usage_turn_days",
        sa.Column("session_file", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("turns", sa.BigInteger(), nullable=False),
        sa.Column("placed", sa.BigInteger(), nullable=False),
        sa.Column("input_tokens", sa.BigInteger(), nullable=False),
        sa.Column("output_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_read_tokens", sa.BigInteger(), nullable=False),
        sa.Column("cache_creation_tokens", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint(
            "session_file", "user_id", "day", name="uq_usage_turn_days", postgresql_nulls_not_distinct=True
        ),
    )
    bind = op.get_bind()
    row_count = bind.execute(sa.text("SELECT COUNT(*) FROM usage_turns")).scalar() or 0
    if row_count <= _IN_PLACE_BACKFILL_ROW_THRESHOLD:
        op.execute(
            sa.text(
                "INSERT INTO usage_turn_days (session_file, user_id, day, turns, placed, input_tokens, "
                "output_tokens, cache_read_tokens, cache_creation_tokens) "
                "SELECT session_file, user_id, CAST((occurred_at AT TIME ZONE 'UTC') AS DATE), COUNT(*), "
                "COUNT(occurred_at), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), "
                "SUM(cache_creation_tokens) FROM usage_turns GROUP BY 1, 2, 3"
            )
        )
        return
    logger.warning(
        "usage_turns has %d rows (over the %d in-place-backfill threshold): created usage_turn_days but "
        "skipped populating it during the startup migration. Activity reads stay correct, reading usage_turns "
        "for every session not yet rolled up; new writes are rolled up as they land. Run this once, off-peak "
        "(batched, idempotent, safe to interrupt and re-run): %s",
        row_count,
        _IN_PLACE_BACKFILL_ROW_THRESHOLD,
        _BACKFILL_COMMAND,
    )


def downgrade() -> None:
    op.drop_table("usage_turn_days")
