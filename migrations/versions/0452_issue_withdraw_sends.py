"""Issue triage: the withdraw message to the support tracker, sent and retried from its released key

Revision ID: 0452_issue_withdraw_sends
Revises: 0451_standing_capture_telemetry
Create Date: 2026-10-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0452_issue_withdraw_sends"
down_revision: str | Sequence[str] | None = "0451_standing_capture_telemetry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_released_keys", sa.Column("withdraw_answered_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("issue_released_keys", sa.Column("withdraw_outcome", sa.String(), nullable=True))
    op.add_column(
        "issue_released_keys",
        sa.Column("withdraw_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.add_column(
        "issue_released_keys", sa.Column("withdraw_next_attempt_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("issue_released_keys", sa.Column("withdraw_error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_released_keys", "withdraw_error")
    op.drop_column("issue_released_keys", "withdraw_next_attempt_at")
    op.drop_column("issue_released_keys", "withdraw_attempts")
    op.drop_column("issue_released_keys", "withdraw_outcome")
    op.drop_column("issue_released_keys", "withdraw_answered_at")
