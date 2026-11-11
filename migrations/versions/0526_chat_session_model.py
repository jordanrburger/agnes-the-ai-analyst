"""chat_session_model: the model a person chose for a conversation.

Revision ID: 0526_chat_session_model
Revises: 0525_artifact_owner_transfers
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0526_chat_session_model"
down_revision: str | Sequence[str] | None = "0525_artifact_owner_transfers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("chat_sessions")}
    if "model" not in columns:
        op.add_column("chat_sessions", sa.Column("model", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "model")
