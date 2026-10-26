from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0340_agent_conversation_delivery"
down_revision: str | None = "0339_tool_read_only_hint"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column("thread_posts_consumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column("chat_sessions", sa.Column("thread_posts_consumed_id", sa.String(), nullable=True))
    op.add_column("personal_agent_outbox", sa.Column("target_session_id", sa.String(), nullable=True))
    op.add_column("personal_agent_outbox", sa.Column("target_client_msg_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("personal_agent_outbox", "target_client_msg_id")
    op.drop_column("personal_agent_outbox", "target_session_id")
    op.drop_column("chat_sessions", "thread_posts_consumed_id")
    op.drop_column("chat_sessions", "thread_posts_consumed_at")
