from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0658_user_agent_listings"
down_revision: str | Sequence[str] | None = "0657_claims_file_corpus_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_agent_listings",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("listed", sa.Boolean(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_id", "agent_id", name="pk_user_agent_listings"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="CASCADE"),
    )
    op.execute(
        """
        INSERT INTO user_agent_listings (user_id, agent_id, listed)
        SELECT DISTINCT u.id, a.id, TRUE
        FROM chat_sessions s
        JOIN users u ON u.email = s.user_email
        JOIN agents a ON a.id = s.agent_id
        WHERE a.owner_user_id <> u.id
          AND NOT a.is_default
          AND a.deleted_at IS NULL
          AND EXISTS (
            SELECT 1 FROM chat_messages m WHERE m.session_id = s.id AND m.role = 'user'
          )
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_table("user_agent_listings")
