"""chat channel messages: the members a message mentions

Revision ID: 0352_chat_channel_message_mentions
Revises: 0351_decision_requests
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0352_chat_channel_message_mentions"
down_revision: str | Sequence[str] | None = "0351_decision_requests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {c["name"] for c in inspector.get_columns("chat_channel_messages")}
    if "mentioned_user_ids" not in columns:
        op.add_column(
            "chat_channel_messages",
            sa.Column("mentioned_user_ids", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        )


def downgrade() -> None:
    op.drop_column("chat_channel_messages", "mentioned_user_ids")
