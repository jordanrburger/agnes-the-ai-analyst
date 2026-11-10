"""token_scopes_expiry: the token scopes of a personal access token and when its expiry was warned of.

Revision ID: 0513_token_scopes_expiry
Revises: 0512_service_account_owner
Create Date: 2026-11-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0513_token_scopes_expiry"
down_revision: str | Sequence[str] | None = "0512_service_account_owner"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "personal_access_tokens",
        sa.Column("token_scopes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("personal_access_tokens", sa.Column("expiry_warned_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("personal_access_tokens", "expiry_warned_at")
    op.drop_column("personal_access_tokens", "token_scopes")
