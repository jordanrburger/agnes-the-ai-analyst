"""session_failure_issues + session_facets.tool_error_count_by_name

Revision ID: 0314_session_failure_issues
Revises: 0313_session_facets_user_agent
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0314_session_failure_issues"
down_revision: str | Sequence[str] | None = "0313_session_facets_user_agent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("tool_error_count_by_name", sa.JSON(), nullable=True))
    op.create_table(
        "session_failure_issues",
        sa.Column("cluster_key", sa.String(), primary_key=True),
        sa.Column("failure_type", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column(
            "issue_id",
            sa.String(),
            sa.ForeignKey("issue_reports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("attached", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("filed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_index("ix_session_failure_issues_issue_id", "session_failure_issues", ["issue_id"])


def downgrade() -> None:
    op.drop_index("ix_session_failure_issues_issue_id", table_name="session_failure_issues")
    op.drop_table("session_failure_issues")
    op.drop_column("session_facets", "tool_error_count_by_name")
