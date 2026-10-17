from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0348_chat_channel_read_marks"
down_revision: str | None = "0347_memory_signals_personal"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_channel_read_marks",
        sa.Column(
            "thread_id", sa.String(), sa.ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("last_read_seq", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
    )
    op.create_index("idx_chat_channel_read_marks_user", "chat_channel_read_marks", ["user_id"])
    op.add_column(
        "chat_channel_members",
        sa.Column(
            "joined_seq_by_thread",
            postgresql.JSONB(),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE chat_channel_members m SET joined_seq_by_thread = COALESCE("
        "(SELECT jsonb_object_agg(t.id, t.message_seq) FROM chat_channel_threads t WHERE t.channel_id = m.channel_id), "
        "'{}'::jsonb)"
    )


def downgrade() -> None:
    op.drop_column("chat_channel_members", "joined_seq_by_thread")
    op.drop_index("idx_chat_channel_read_marks_user", table_name="chat_channel_read_marks")
    op.drop_table("chat_channel_read_marks")
