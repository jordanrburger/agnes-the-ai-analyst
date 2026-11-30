"""client_sessions.organization_id and usage_session_summary.claude_account: which Claude account a session ran under.

Revision ID: 0692_session_claude_account
Revises: 0691_source_modified_by
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0692_session_claude_account"
down_revision: str | Sequence[str] | None = "0691_source_modified_by"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_sessions", sa.Column("organization_id", sa.String(), nullable=True))
    op.add_column("usage_session_summary", sa.Column("claude_account", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("usage_session_summary", "claude_account")
    op.drop_column("client_sessions", "organization_id")
