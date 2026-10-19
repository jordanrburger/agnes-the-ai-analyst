"""rolling notification counts: the last count a per-person rolling Inbox item announced

Revision ID: 0360_rolling_notification_counts
Revises: 0359_agent_contacts_questions
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0360_rolling_notification_counts"
down_revision: str | Sequence[str] | None = "0359_agent_contacts_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "rolling_notification_counts" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "rolling_notification_counts",
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_key", sa.Text(), nullable=False),
        sa.Column("last_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "event_key", name="pk_rolling_notification_counts"),
    )


def downgrade() -> None:
    op.drop_table("rolling_notification_counts")
