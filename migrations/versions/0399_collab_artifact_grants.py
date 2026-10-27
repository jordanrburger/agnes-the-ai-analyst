"""chat channels: what a Collaborative Session granted a member on its artifact, so leaving restores what they had before, and one live Collaborative Session per promoted conversation (older live duplicates are archived first)

Revision ID: 0399_collab_artifact_grants
Revises: 0398_member_sessions
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0399_collab_artifact_grants"
down_revision: str | Sequence[str] | None = "0398_member_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_channel_artifact_grants",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("previous_level", sa.String(), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("channel_id", "user_id", "artifact_id", name="pk_chat_channel_artifact_grants"),
    )
    op.execute(
        "UPDATE chat_channels SET archived_at = now() WHERE id IN ("
        "SELECT id FROM (SELECT id, row_number() OVER (PARTITION BY source_conversation_id "
        "ORDER BY created_at DESC, id DESC) AS rn FROM chat_channels "
        "WHERE source_conversation_id IS NOT NULL AND archived_at IS NULL) ranked WHERE rn > 1)"
    )
    op.create_index(
        "uq_chat_channels_live_source_conversation",
        "chat_channels",
        ["source_conversation_id"],
        unique=True,
        postgresql_where=sa.text("source_conversation_id IS NOT NULL AND archived_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_chat_channels_live_source_conversation", table_name="chat_channels")
    op.drop_table("chat_channel_artifact_grants")
