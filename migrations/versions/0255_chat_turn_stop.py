from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0255_chat_turn_stop"
down_revision: str | None = "0254_metric_approvals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("chat_turns", sa.Column("stop_requested_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_turns", sa.Column("stop_requested_by", sa.String(), nullable=True))
    op.add_column("chat_turns", sa.Column("stop_confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("chat_turns", sa.Column("stop_confirm_source", sa.String(), nullable=True))
    op.add_column("chat_turns", sa.Column("stop_signalled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "chat_turns",
        sa.Column("stop_signal_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
    )
    op.create_index(
        "idx_chat_turns_stop_pending",
        "chat_turns",
        ["stop_signalled_at"],
        unique=False,
        postgresql_where=sa.text("stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("idx_chat_turns_stop_pending", table_name="chat_turns")
    op.drop_column("chat_turns", "stop_signal_attempts")
    op.drop_column("chat_turns", "stop_signalled_at")
    op.drop_column("chat_turns", "stop_confirm_source")
    op.drop_column("chat_turns", "stop_confirmed_at")
    op.drop_column("chat_turns", "stop_requested_by")
    op.drop_column("chat_turns", "stop_requested_at")
