from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0533_google_chat"
down_revision: str | Sequence[str] | None = "0532_drop_required_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "google_chat_bindings",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("directory_id", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("space", sa.String(), nullable=True),
        sa.Column("key_fingerprint", sa.String(), nullable=False),
        sa.Column(
            "verified_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("dm_missing_until", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_preferences",
        sa.Column("google_chat_notifications", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column(
        "personal_agent_outbox",
        sa.Column("google_chat_state", sa.String(), nullable=False, server_default=sa.text("'skipped'")),
    )
    op.create_check_constraint(
        "ck_personal_agent_outbox_google_chat",
        "personal_agent_outbox",
        "google_chat_state IN ('pending', 'sent', 'uncertain', 'skipped')",
    )
    op.alter_column("personal_agent_outbox", "google_chat_state", server_default=sa.text("'pending'"))


def downgrade() -> None:
    op.drop_constraint("ck_personal_agent_outbox_google_chat", "personal_agent_outbox", type_="check")
    op.drop_column("personal_agent_outbox", "google_chat_state")
    op.drop_column("user_preferences", "google_chat_notifications")
    op.drop_table("google_chat_bindings")
