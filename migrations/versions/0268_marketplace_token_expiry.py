"""marketplace token expiry: the recorded expiry of a marketplace's git credential

Revision ID: 0268_marketplace_token_expiry
Revises: 0267_memory_checks
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0268_marketplace_token_expiry"
down_revision: str | Sequence[str] | None = "0267_memory_checks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "marketplace_registry",
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("marketplace_registry", "token_expires_at")
