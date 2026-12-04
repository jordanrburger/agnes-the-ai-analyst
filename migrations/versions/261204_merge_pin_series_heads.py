"""merge_pin_series_heads

Revision ID: 261204_merge_pin_series_heads
Revises: 261203_home_pin_series, 261203_push_card_decide
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "261204_merge_pin_series_heads"
down_revision: str | Sequence[str] | None = ("261203_home_pin_series", "261203_push_card_decide")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
