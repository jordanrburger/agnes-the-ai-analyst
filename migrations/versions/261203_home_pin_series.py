"""home pin values: the series an app number reads as, so the tile charts on first read

Revision ID: 261203_home_pin_series
Revises: 261203_comment_reactions
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "261203_home_pin_series"
down_revision: str | Sequence[str] | None = "261203_comment_reactions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("home_pin_values", sa.Column("series", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("home_pin_values", "series")
