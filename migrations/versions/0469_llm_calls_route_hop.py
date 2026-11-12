"""llm_calls.route_hop

Revision ID: 0469_llm_calls_route_hop
Revises: 0468_data_app_user_tags
Create Date: 2026-11-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0469_llm_calls_route_hop"
down_revision: str | Sequence[str] | None = "0468_data_app_user_tags"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("llm_calls", sa.Column("route_hop", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("llm_calls", "route_hop")
