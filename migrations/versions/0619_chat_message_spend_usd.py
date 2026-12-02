"""The price the per-person daily spend cap charged for an assistant message.

Revision ID: 0619_chat_message_spend_usd
Revises: 0618_directory_person_read_error
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0619_chat_message_spend_usd"
down_revision: str | None = "0618_directory_person_read_error"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE chat_messages ADD COLUMN spend_usd double precision")


def downgrade() -> None:
    op.execute("ALTER TABLE chat_messages DROP COLUMN IF EXISTS spend_usd")
