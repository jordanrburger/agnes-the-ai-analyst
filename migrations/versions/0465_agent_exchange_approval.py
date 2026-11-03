"""Agent exchanges: the approval mode an exchange was asked under

Revision ID: 0465_agent_exchange_approval
Revises: 0464_ops_turn_outcomes
Create Date: 2026-11-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0465_agent_exchange_approval"
down_revision: str | Sequence[str] | None = "0464_ops_turn_outcomes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_exchanges", sa.Column("approval", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_exchanges", "approval")
