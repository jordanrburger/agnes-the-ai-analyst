from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0677_brain_conflict_comments"
down_revision = "0676_brain_pages_brains"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "brain_conflict_comments",
        sa.Column("proposal_id", sa.String(), primary_key=True),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("item_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), server_default="open", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("replied_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("state in ('open','replied')", name="ck_brain_conflict_comments_state"),
    )
    op.create_index("ix_brain_conflict_comments_state", "brain_conflict_comments", ["state"])


def downgrade() -> None:
    op.drop_index("ix_brain_conflict_comments_state", table_name="brain_conflict_comments")
    op.drop_table("brain_conflict_comments")
