"""session_facets.knowledge_signals: where organisational knowledge moved in a conversation

Revision ID: 0191_facets_knowledge_signals
Revises: 0190_artifact_content_systems
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_facets_knowledge_signals"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("knowledge_signals", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "knowledge_signals")
