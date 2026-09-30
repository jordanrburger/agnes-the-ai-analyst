"""People mentioned in an artifact comment or reply.

Mentions are stored as data, one row per (comment or reply, person), so a
notification can be delivered, retried and deduplicated without parsing the
text. ``target_id`` is the thread id (``pct_…``) or the reply id (``pcr_…``)
the person was mentioned in; ``delivered_at`` is stamped once the
notification went out or was deliberately dropped.

PG-only, like the comment tables (A3 PG-first ratchet): no `src/db.py` step.

Revision ID: 0180_artifact_comment_mentions
Revises: 0179_agent_runs_attention_tool
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0180_artifact_comment_mentions"
down_revision: str | None = "0179_agent_runs_attention_tool"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "artifact_comment_mentions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "thread_id",
            sa.String(),
            sa.ForeignKey("artifact_comment_threads.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_id", sa.String(), nullable=False),
        sa.Column("mentioned_user_id", sa.String(), nullable=False),
        sa.Column("mentioned_by_user_id", sa.String(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("target_id", "mentioned_user_id", name="uq_artifact_comment_mentions_target_user"),
    )
    op.create_index("ix_artifact_comment_mentions_thread", "artifact_comment_mentions", ["thread_id"])


def downgrade() -> None:
    op.drop_index("ix_artifact_comment_mentions_thread", table_name="artifact_comment_mentions")
    op.drop_table("artifact_comment_mentions")
