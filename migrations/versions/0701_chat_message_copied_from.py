"""A message copied into a topic by Continue from here names the message it was copied from.

Revision ID: 0701_chat_message_copied_from
Revises: 0700_clear_false_outside_marks
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0701_chat_message_copied_from"
down_revision: str | None = "0700_clear_false_outside_marks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE chat_messages ADD COLUMN copied_from_message_id varchar")


def downgrade() -> None:
    op.execute("ALTER TABLE chat_messages DROP COLUMN IF EXISTS copied_from_message_id")
