"""data apps files cache ttl

Revision ID: 0336_data_apps_files_cache_ttl
Revises: 0335_data_app_collaborators
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0336_data_apps_files_cache_ttl"
down_revision: str | None = "0335_data_app_collaborators"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_apps",
        sa.Column("files_cache_ttl_s", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("data_apps", "files_cache_ttl_s")
