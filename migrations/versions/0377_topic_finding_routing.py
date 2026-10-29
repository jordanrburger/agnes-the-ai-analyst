"""session analysis: the skill-or-memory routing decision on a Topic Finding

Revision ID: 0377_topic_finding_routing
Revises: 0440_agent_schedule_management
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0377_topic_finding_routing"
down_revision: str | Sequence[str] | None = "0440_agent_schedule_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_topic_findings", sa.Column("routing", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_topic_findings", "routing")
