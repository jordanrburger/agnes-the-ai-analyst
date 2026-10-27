"""usage_turn_days: split each day by model, so cost can be priced from the rollup.

Revision ID: 0407_usage_turn_days_model
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-26
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0407_usage_turn_days_model"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_IN_PLACE_BACKFILL_ROW_THRESHOLD = 5_000_000
_BACKFILL_COMMAND = "python scripts/backfill_usage_turn_days.py"
_SUMS = "COUNT(*), COUNT(occurred_at), SUM(input_tokens), SUM(output_tokens), SUM(cache_read_tokens), SUM(cache_creation_tokens)"
_DAY = "CAST((occurred_at AT TIME ZONE 'UTC') AS DATE)"
_TOKENS = "turns, placed, input_tokens, output_tokens, cache_read_tokens, cache_creation_tokens"


def _refill(keys: str, select_keys: str) -> None:
    bind = op.get_bind()
    row_count = bind.execute(sa.text("SELECT COUNT(*) FROM usage_turns")).scalar() or 0
    if row_count <= _IN_PLACE_BACKFILL_ROW_THRESHOLD:
        op.execute(
            sa.text(
                f"INSERT INTO usage_turn_days ({keys}, {_TOKENS}) "
                f"SELECT {select_keys}, {_SUMS} FROM usage_turns GROUP BY {select_keys}"
            )
        )
        return
    logger.warning(
        "usage_turns has %d rows (over the %d in-place-backfill threshold): emptied usage_turn_days and "
        "skipped refilling it during the startup migration. Activity and cost reads stay correct, reading "
        "usage_turns for every session not yet rolled up; new writes are rolled up as they land. Run this "
        "once, off-peak (batched, idempotent, safe to interrupt and re-run): %s",
        row_count,
        _IN_PLACE_BACKFILL_ROW_THRESHOLD,
        _BACKFILL_COMMAND,
    )


def upgrade() -> None:
    op.execute(sa.text("TRUNCATE usage_turn_days"))
    op.drop_constraint("uq_usage_turn_days", "usage_turn_days", type_="unique")
    op.add_column("usage_turn_days", sa.Column("model", sa.String(), nullable=True))
    _refill("session_file, user_id, day, model", f"session_file, user_id, {_DAY}, COALESCE(model, '')")
    op.create_unique_constraint(
        "uq_usage_turn_days",
        "usage_turn_days",
        ["session_file", "user_id", "day", "model"],
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_usage_turn_days_unmodelled",
        "usage_turn_days",
        ["session_file"],
        postgresql_where=sa.text("model IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_usage_turn_days_unmodelled", table_name="usage_turn_days")
    op.execute(sa.text("TRUNCATE usage_turn_days"))
    op.drop_constraint("uq_usage_turn_days", "usage_turn_days", type_="unique")
    op.drop_column("usage_turn_days", "model")
    _refill("session_file, user_id, day", f"session_file, user_id, {_DAY}")
    op.create_unique_constraint(
        "uq_usage_turn_days",
        "usage_turn_days",
        ["session_file", "user_id", "day"],
        postgresql_nulls_not_distinct=True,
    )
