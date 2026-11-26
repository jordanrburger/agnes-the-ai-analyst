"""data apps stop paused after

Revision ID: 0668_data_apps_stop_paused_after
Revises: 0667_facet_embeddings_per_model
Create Date: 2026-11-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0668_data_apps_stop_paused_after"
down_revision: str | Sequence[str] | None = "0667_facet_embeddings_per_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("data_apps", sa.Column("stop_paused_after_s", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_data_apps_stop_paused_after_s",
        "data_apps",
        "stop_paused_after_s IS NULL OR stop_paused_after_s >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_data_apps_stop_paused_after_s", "data_apps", type_="check")
    op.drop_column("data_apps", "stop_paused_after_s")
