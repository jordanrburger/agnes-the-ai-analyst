"""embedding_fill: the saved position of the walk that fills the vectors of one embedding model

Revision ID: 0708_embedding_fill
Revises: 0707_chat_message_copied_from
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0708_embedding_fill"
down_revision: str | Sequence[str] | None = "0707_chat_message_copied_from"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "embedding_fill",
        sa.Column("model", sa.String(), primary_key=True),
        sa.Column("after_id", sa.String(), nullable=True),
        sa.Column("found", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("done", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("pass_started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("embedding_fill")
