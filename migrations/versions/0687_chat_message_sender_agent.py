"""chat_messages.sender_agent_id and sender_session_id for Agent Messages

Revision ID: 0687_chat_message_sender
Revises: 0686_drop_agent_messaging
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0687_chat_message_sender"
down_revision: str | Sequence[str] | None = "0686_drop_agent_messaging"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("sender_agent_id", sa.String(), nullable=True))
    op.add_column("chat_messages", sa.Column("sender_session_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "sender_session_id")
    op.drop_column("chat_messages", "sender_agent_id")
