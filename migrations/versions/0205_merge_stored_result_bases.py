from __future__ import annotations

from collections.abc import Sequence

revision: str = "0205_merge_stored_result_bases"
down_revision: str | Sequence[str] | None = (
    "0189_stored_result_bases",
    "0204_chat_session_delegated_from",
    "0211_wallet_scan_failure",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
