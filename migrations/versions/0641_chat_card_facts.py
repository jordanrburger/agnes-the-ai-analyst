from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0641_chat_card_facts"
down_revision = "0640_drop_co_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_card_facts",
        sa.Column("session_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("request_id", sa.String(), primary_key=True, nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("raised_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_surface", sa.String(), nullable=True),
    )
    op.create_index("ix_chat_card_facts_raised", "chat_card_facts", ["raised_at"])
    op.add_column("push_deliveries", sa.Column("first_opened_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("push_deliveries", "first_opened_at")
    op.drop_index("ix_chat_card_facts_raised", table_name="chat_card_facts")
    op.drop_table("chat_card_facts")
