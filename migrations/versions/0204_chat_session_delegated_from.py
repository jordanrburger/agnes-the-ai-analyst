"""chat_sessions.delegated_from: the session a delegate child was spawned from

Revision ID: 0204_chat_session_delegated_from
Revises: 0203_chat_session_private_since
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0204_chat_session_delegated_from"
down_revision: str | Sequence[str] | None = "0203_chat_session_private_since"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("delegated_from", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "delegated_from")
