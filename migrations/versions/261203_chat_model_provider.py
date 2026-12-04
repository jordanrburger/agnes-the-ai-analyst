"""chat_model_provider

Revision ID: 261203_chat_model_provider
Revises: 261203_push_card_decide
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_chat_model_provider"
down_revision: str | Sequence[str] | None = "261203_push_card_decide"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_sessions", sa.Column("model_provider", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_sessions", "model_provider")
