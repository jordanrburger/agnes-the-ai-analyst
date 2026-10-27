"""chat channels: an index for a lender's list of the uses of their harness

Revision ID: 0412_harness_uses_index
Revises: 0411_collab_artifact_grants
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0412_harness_uses_index"
down_revision: str | Sequence[str] | None = "0411_collab_artifact_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "idx_chat_channel_tool_calls_contributor",
        "chat_channel_tool_calls",
        ["channel_id", "contributor_user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_chat_channel_tool_calls_contributor", table_name="chat_channel_tool_calls")
