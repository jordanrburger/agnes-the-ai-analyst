"""data apps asleep since

Revision ID: 0685_data_apps_asleep_since
Revises: 0684_data_apps_stop_paused_after
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0685_data_apps_asleep_since"
down_revision: str | Sequence[str] | None = "0684_data_apps_stop_paused_after"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("data_apps", sa.Column("asleep_since", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("data_apps", "asleep_since")
