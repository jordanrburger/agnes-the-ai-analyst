"""marketplace manifest_dir: read a registered marketplace's manifest from a subfolder of its clone

Revision ID: 0374_marketplace_manifest_dir
Revises: 0373_users_slack_user_id_unique
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0374_marketplace_manifest_dir"
down_revision: str | Sequence[str] | None = "0373_users_slack_user_id_unique"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "marketplace_registry",
        sa.Column("manifest_dir", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("marketplace_registry", "manifest_dir")
