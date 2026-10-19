"""open questions: stored grouping (pinned groups, split-outs, owning domain) per question key

Revision ID: 0362_memory_open_question_groups
Revises: 0361_rolling_notification_counts
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0362_memory_open_question_groups"
down_revision: str | Sequence[str] | None = "0361_rolling_notification_counts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "memory_open_question_groups" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "memory_open_question_groups",
        sa.Column("question_key", sa.Text(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=True),
        sa.Column("split", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("domain_id", sa.String(), sa.ForeignKey("memory_domains.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("question_key", name="pk_memory_open_question_groups"),
        sa.CheckConstraint("NOT split OR group_id IS NULL", name="ck_memory_open_question_groups_split"),
    )
    op.create_index("ix_memory_open_question_groups_group", "memory_open_question_groups", ["group_id"])


def downgrade() -> None:
    op.drop_index("ix_memory_open_question_groups_group", table_name="memory_open_question_groups")
    op.drop_table("memory_open_question_groups")
