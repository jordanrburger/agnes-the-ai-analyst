"""issue_comment_automated

Revision ID: 0654_issue_comment_automated
Revises: 0653_embedding_serving
Create Date: 2026-11-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0654_issue_comment_automated"
down_revision: str | Sequence[str] | None = "0653_embedding_serving"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_comments", sa.Column("automated", sa.Boolean(), server_default=sa.text("false"), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("issue_comments", "automated")
