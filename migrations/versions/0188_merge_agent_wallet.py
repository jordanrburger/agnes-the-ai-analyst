from __future__ import annotations

from collections.abc import Sequence

revision: str = "0188_merge_agent_wallet"
down_revision: str | Sequence[str] | None = (
    "0185_agent_wallet",
    "0187_table_enforcement_mode",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
