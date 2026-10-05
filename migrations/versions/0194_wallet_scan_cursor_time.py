from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0194_wallet_scan_cursor_time"
down_revision: str | None = "0193_wallet_finance_controls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("wallets", sa.Column("scan_cursor_time", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("wallets", "scan_cursor_time")
