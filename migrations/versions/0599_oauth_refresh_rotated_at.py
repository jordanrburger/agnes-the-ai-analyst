"""oauth refresh tokens: when a token was exchanged for its successor

Revision ID: 0599_oauth_refresh_rotated_at
Revises: 0598_session_classification_seen
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0599_oauth_refresh_rotated_at"
down_revision: str | Sequence[str] | None = "0598_session_classification_seen"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("oauth_refresh_tokens", sa.Column("rotated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("oauth_refresh_tokens", "rotated_at")
