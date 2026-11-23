from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0638_drop_co_sessions"
down_revision = "0637_search_section_origin"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("idx_chat_session_participants_user", table_name="chat_session_participants")
    op.drop_table("chat_session_participants")
    op.drop_column("chat_sessions", "is_co_session")


def downgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column("is_co_session", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
    )
    op.create_table(
        "chat_session_participants",
        sa.Column("id", sa.String(), primary_key=True, nullable=False),
        sa.Column(
            "session_id",
            sa.String(),
            sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("session_id", "user_email", name="uq_participant_session_user"),
    )
    op.create_index(
        "idx_chat_session_participants_user",
        "chat_session_participants",
        ["user_email", "session_id"],
    )
