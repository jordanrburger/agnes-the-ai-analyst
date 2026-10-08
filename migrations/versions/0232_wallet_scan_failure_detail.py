from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0232_wallet_scan_failure_detail"
down_revision: str | tuple[str, ...] | None = "0231_drop_legacy_memory_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("wallets", sa.Column("scan_failure_detail", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("wallets", "scan_failure_detail")
