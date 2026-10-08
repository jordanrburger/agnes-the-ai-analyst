"""Wallet purchases: index on (session_id, turn_id) for run transcripts.

Revision ID: 0223_purchases_session_turn
Revises: 0222_agent_scope_plugin_ids
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0223_purchases_session_turn"
down_revision: str | Sequence[str] | None = "0222_agent_scope_plugin_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_wallet_purchases_session_turn", "wallet_purchases", ["session_id", "turn_id"])


def downgrade() -> None:
    op.drop_index("ix_wallet_purchases_session_turn", table_name="wallet_purchases")
