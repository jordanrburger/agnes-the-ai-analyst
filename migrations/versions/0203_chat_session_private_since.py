"""chat_sessions.private_since: a session that read data as its starter stays private to them

Revision ID: 0203_chat_session_private_since
Revises: 0202_source_cred_generation_seq
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0203_chat_session_private_since"
down_revision: str | Sequence[str] | None = "0202_source_cred_generation_seq"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("private_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "private_since")
