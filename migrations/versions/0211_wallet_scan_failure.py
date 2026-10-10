from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0211_wallet_scan_failure"
down_revision: str | tuple[str, ...] | None = ("0210_notifications", "0201_bigquery_enforcement_epoch")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("wallets", sa.Column("scan_failure", sa.String(), nullable=True))
    op.add_column("wallets", sa.Column("scan_failed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("wallets", "scan_failed_at")
    op.drop_column("wallets", "scan_failure")
