"""session analysis: is_probe on facets, fit_mode on topic runs

Revision ID: 0297_session_probe_and_fit_mode
Revises: 0296_memory_signal_consumption
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0297_session_probe_and_fit_mode"
down_revision: str | Sequence[str] | None = "0296_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "session_facets",
        sa.Column("is_probe", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "session_topic_runs",
        sa.Column("fit_mode", sa.String(), server_default=sa.text("'cold'"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("session_topic_runs", "fit_mode")
    op.drop_column("session_facets", "is_probe")
