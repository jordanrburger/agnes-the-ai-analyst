"""Issue triage: a released report sent back to the support tracker, with its rebind sent and retried

Revision ID: 0453_issue_relinks
Revises: 0452_issue_withdraw_sends
Create Date: 2026-10-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0453_issue_relinks"
down_revision: str | Sequence[str] | None = "0452_issue_withdraw_sends"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "issue_relinks",
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("from_key", sa.String(), primary_key=True),
        sa.Column("cause", sa.String(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fence_old_key", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "move_id", sa.String(), sa.ForeignKey("issue_responder_moves.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "relinked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answered_key", sa.String(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint("cause IN ('decline', 'withdraw')", name="ck_issue_relinks_cause"),
    )


def downgrade() -> None:
    op.drop_table("issue_relinks")
