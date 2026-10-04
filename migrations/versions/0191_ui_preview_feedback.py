from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_ui_preview_feedback"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ui_preview_feedback",
        sa.Column("preview_key", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("visit_days", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("vote", sa.SmallInteger(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("voted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("vote IN (-1, 1)", name="ck_ui_preview_feedback_vote"),
        sa.PrimaryKeyConstraint("preview_key", "user_id"),
    )


def downgrade() -> None:
    op.drop_table("ui_preview_feedback")
