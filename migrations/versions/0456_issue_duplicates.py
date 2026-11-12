"""Issue reports: a report marked a duplicate of another, and the other report each responder move names

Revision ID: 0456_issue_duplicates
Revises: 0455_issue_participants
Create Date: 2026-11-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0456_issue_duplicates"
down_revision: str | Sequence[str] | None = "0455_issue_participants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_responder_moves",
        sa.Column(
            "related_issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="SET NULL"), nullable=True
        ),
    )
    op.create_table(
        "issue_duplicates",
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("original_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "move_id", sa.String(), sa.ForeignKey("issue_responder_moves.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("marked_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("issue_id <> original_id", name="ck_issue_duplicates_not_self"),
    )
    op.create_index("idx_issue_duplicates_original", "issue_duplicates", ["original_id"])


def downgrade() -> None:
    op.drop_index("idx_issue_duplicates_original", table_name="issue_duplicates")
    op.drop_table("issue_duplicates")
    op.drop_column("issue_responder_moves", "related_issue_id")
