"""Issue triage: tracker keys released from a report, and a named actor on a responder move

Revision ID: 0442_issue_released_keys
Revises: 0441_agent_findings
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0442_issue_released_keys"
down_revision: str | Sequence[str] | None = "0441_agent_findings"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_responder_moves", sa.Column("actor_name", sa.String(), nullable=True))
    op.create_table(
        "issue_released_keys",
        sa.Column("issue_id", sa.String(), nullable=False),
        sa.Column("external_key", sa.String(), nullable=False),
        sa.Column("cause", sa.String(), nullable=False),
        sa.Column("move_id", sa.String(), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("cause IN ('decline', 'withdraw')", name="ck_issue_released_keys_cause"),
        sa.ForeignKeyConstraint(["issue_id"], ["issue_reports.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["move_id"], ["issue_responder_moves.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("issue_id", "external_key"),
    )


def downgrade() -> None:
    op.drop_table("issue_released_keys")
    op.drop_column("issue_responder_moves", "actor_name")
