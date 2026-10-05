"""chat_sessions.origin

Revision ID: 0185_chat_session_origin
Revises: 0184_source_user_credentials
Create Date: 2026-10-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0185_chat_session_origin"
down_revision: str | Sequence[str] | None = "0184_source_user_credentials"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("origin", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "origin")
