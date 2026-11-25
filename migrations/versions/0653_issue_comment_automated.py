"""issue_comment_automated

Revision ID: 0653_issue_comment_automated
Revises: 0652_package_access_requests
Create Date: 2026-11-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0653_issue_comment_automated"
down_revision: str | Sequence[str] | None = "0652_package_access_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_comments", sa.Column("automated", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )
    op.execute(
        "UPDATE issue_comments c SET automated = true FROM issue_answer_holds h WHERE h.answer_comment_id = c.id"
    )


def downgrade() -> None:
    op.drop_column("issue_comments", "automated")
