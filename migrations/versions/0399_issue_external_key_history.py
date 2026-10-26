"""Issue external key history

Revision ID: 0399_issue_external_key_history
Revises: 0398_agent_instruction_revisions
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0399_issue_external_key_history"
down_revision: str | Sequence[str] | None = "0398_agent_instruction_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_reports",
        sa.Column(
            "external_key_history",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("issue_reports", "external_key_history")
