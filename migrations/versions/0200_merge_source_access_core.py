from __future__ import annotations

from collections.abc import Sequence

revision: str = "0200_merge_source_access_core"
down_revision: str | Sequence[str] | None = (
    "0188_merge_agent_wallet",
    "0206_grant_requirement_default",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
