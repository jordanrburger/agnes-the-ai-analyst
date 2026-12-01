from __future__ import annotations

from collections.abc import Sequence

revision: str = "0709_merge_drop_signals_lift"
down_revision: str | Sequence[str] | None = ("0707_chat_message_copied_from", "0708_drop_data_app_signals")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
