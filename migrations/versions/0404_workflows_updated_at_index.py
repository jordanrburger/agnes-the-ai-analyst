"""Index workflows by recency so the list can page newest first

Revision ID: 0404_workflows_updated_at_index
Revises: 0403_agent_workflows
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0404_workflows_updated_at_index"
down_revision: str | Sequence[str] | None = "0403_agent_workflows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_workflows_recent",
        "workflows",
        [sa.text("updated_at DESC"), sa.text("artifact_id DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_workflows_recent", table_name="workflows")
