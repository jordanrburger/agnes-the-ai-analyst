"""wallet_notice_settings.muted_kinds: informational Agent Wallet notice kinds a person hides from their own view and delivery

Revision ID: 0200_wallet_notice_muted_kinds
Revises: 0199_memory_signals
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0200_wallet_notice_muted_kinds"
down_revision: str | None = "0199_memory_signals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "wallet_notice_settings",
        sa.Column(
            "muted_kinds",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )


def downgrade() -> None:
    op.drop_column("wallet_notice_settings", "muted_kinds")
