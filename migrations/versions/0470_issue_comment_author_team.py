"""issue_comments.author_team

Revision ID: 0470_issue_comment_author_team
Revises: 0469_llm_calls_route_hop
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0470_issue_comment_author_team"
down_revision: str | Sequence[str] | None = "0469_llm_calls_route_hop"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_comments", sa.Column("author_team", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_comments", "author_team")
