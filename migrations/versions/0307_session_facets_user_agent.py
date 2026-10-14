"""session_facets.user_id and agent_id: whose conversation, driven by which agent

Revision ID: 0307_session_facets_user_agent
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0307_session_facets_user_agent"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("user_id", sa.String(), nullable=True))
    op.add_column("session_facets", sa.Column("agent_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "agent_id")
    op.drop_column("session_facets", "user_id")
