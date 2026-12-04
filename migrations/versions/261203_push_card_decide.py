"""push_card_decide

Revision ID: 261203_push_card_decide
Revises: 261203_comment_reactions
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_push_card_decide"
down_revision: str | Sequence[str] | None = "261203_comment_reactions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("push_deliveries", sa.Column("decide", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("push_deliveries", sa.Column("card_summary", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("push_deliveries", "card_summary")
    op.drop_column("push_deliveries", "decide")
