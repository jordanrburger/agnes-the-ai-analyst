"""memory signals: the person who typed every cited turn, when one person did

Revision ID: 0367_memory_signals_author
Revises: 0366_agent_schedule_proposals
Create Date: 2026-10-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0367_memory_signals_author"
down_revision: str | Sequence[str] | None = "0366_agent_schedule_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_signals", sa.Column("author_user_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("memory_signals", "author_user_id")
