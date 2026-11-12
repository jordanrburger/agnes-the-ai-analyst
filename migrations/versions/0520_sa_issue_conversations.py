from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0520_sa_issue_conversations"
down_revision: str | Sequence[str] | None = "0519_session_failure_signatures"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_failure_issue_conversations",
        sa.Column(
            "issue_id",
            sa.String(),
            sa.ForeignKey("issue_reports.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("thread_id", sa.String(), primary_key=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "attached_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("session_failure_issue_conversations")
