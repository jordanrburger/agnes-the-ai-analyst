"""comment reactions: one reaction per person per artifact comment or reply

Revision ID: 261203_comment_reactions
Revises: 261203_artifact_brain, 261203_brain_score_story_results, 261203_triage_coordinators_desc
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_comment_reactions"
down_revision: str | Sequence[str] | None = (
    "261203_artifact_brain",
    "261203_brain_score_story_results",
    "261203_triage_coordinators_desc",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_comment_reactions",
        sa.Column("target_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column(
            "thread_id",
            sa.String(),
            sa.ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "reply_id",
            sa.String(),
            sa.ForeignKey("artifact_comment_replies.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("reaction", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint("reaction IN ('up', 'down', 'heart')", name="ck_artifact_comment_reactions_reaction"),
    )
    op.create_index("ix_artifact_comment_reactions_thread", "artifact_comment_reactions", ["thread_id"])
    op.create_index("ix_artifact_comment_reactions_reply", "artifact_comment_reactions", ["reply_id"])


def downgrade() -> None:
    op.drop_index("ix_artifact_comment_reactions_reply", table_name="artifact_comment_reactions")
    op.drop_index("ix_artifact_comment_reactions_thread", table_name="artifact_comment_reactions")
    op.drop_table("artifact_comment_reactions")
