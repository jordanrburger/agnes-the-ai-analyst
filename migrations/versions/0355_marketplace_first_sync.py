"""``marketplace_registry.first_synced_at`` and ``marketplace_plugins.version_changed_at``.

Revision ID: 0355_marketplace_first_sync
Revises: 0354_org_snapshot
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0355_marketplace_first_sync"
down_revision: str | Sequence[str] | None = "0354_org_snapshot"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("marketplace_registry", sa.Column("first_synced_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("marketplace_plugins", sa.Column("version_changed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("marketplace_plugins", "version_changed_at")
    op.drop_column("marketplace_registry", "first_synced_at")
