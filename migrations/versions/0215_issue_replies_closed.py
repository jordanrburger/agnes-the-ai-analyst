"""Issue replies closed

Revision ID: 0215_issue_replies_closed
Revises: 0214_mcp_source_member_access
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0215_issue_replies_closed"
down_revision: str | Sequence[str] | None = "0214_mcp_source_member_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "issue_reports",
        sa.Column("external_replies_closed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("issue_reports", "external_replies_closed")
