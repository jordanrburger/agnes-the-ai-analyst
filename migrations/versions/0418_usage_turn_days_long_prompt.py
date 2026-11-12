"""usage_turns.long_prompt and usage_turn_days long_prompt_*: keep calls that crossed a long-prompt tier apart.

Revision ID: 0418_usage_turn_days_long_prompt
Revises: 0417_workflow_approval_decisions
Create Date: 2026-10-27
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0418_usage_turn_days_long_prompt"
down_revision: str | Sequence[str] | None = "0417_workflow_approval_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_IN_PLACE_BACKFILL_ROW_THRESHOLD = 5_000_000
_BACKFILL_COMMAND = "python scripts/backfill_usage_turn_days.py"
_TOKEN_COLUMNS = ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
_LONG_PROMPT_CALL = (
    "surface = 'claude_code' AND input_tokens + cache_read_tokens + cache_creation_tokens > 100000 "
    "AND (lower(btrim(model)) LIKE 'claude-haiku-5-5%' OR lower(btrim(model)) LIKE 'anthropic.claude-haiku-5-5%')"
)


def upgrade() -> None:
    op.add_column(
        "usage_turns", sa.Column("long_prompt", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    for column in _TOKEN_COLUMNS:
        op.add_column(
            "usage_turn_days",
            sa.Column(f"long_prompt_{column}", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        )
    bind = op.get_bind()
    row_count = bind.execute(sa.text("SELECT COUNT(*) FROM usage_turns")).scalar() or 0
    if row_count > _IN_PLACE_BACKFILL_ROW_THRESHOLD:
        logger.warning(
            "usage_turns has %d rows (over the %d in-place-backfill threshold): skipped marking long-prompt "
            "calls in usage_turns and usage_turn_days during the startup migration. Until then every Haiku 5.5 "
            "call already recorded prices at the normal tier; new writes are marked as they land. Run this once, "
            "off-peak (batched, idempotent, safe to interrupt and re-run): %s",
            row_count,
            _IN_PLACE_BACKFILL_ROW_THRESHOLD,
            _BACKFILL_COMMAND,
        )
        return
    op.execute(sa.text(f"UPDATE usage_turns SET long_prompt = TRUE WHERE {_LONG_PROMPT_CALL}"))
    assignments = ", ".join(f"long_prompt_{c} = s.{c}" for c in _TOKEN_COLUMNS)
    sums = ", ".join(f"SUM({c}) AS {c}" for c in _TOKEN_COLUMNS)
    op.execute(
        sa.text(
            f"UPDATE usage_turn_days d SET {assignments} FROM ("
            f"SELECT session_file, user_id, CAST((occurred_at AT TIME ZONE 'UTC') AS DATE) AS day, "
            f"COALESCE(model, '') AS model, {sums} FROM usage_turns WHERE long_prompt GROUP BY 1, 2, 3, 4"
            ") s WHERE d.session_file = s.session_file AND d.user_id IS NOT DISTINCT FROM s.user_id "
            "AND d.day IS NOT DISTINCT FROM s.day AND d.model IS NOT DISTINCT FROM s.model"
        )
    )


def downgrade() -> None:
    for column in _TOKEN_COLUMNS:
        op.drop_column("usage_turn_days", f"long_prompt_{column}")
    op.drop_column("usage_turns", "long_prompt")
