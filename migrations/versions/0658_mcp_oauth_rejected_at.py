"""mcp_oauth_rejected_at

Revision ID: 0658_mcp_oauth_rejected_at
Revises: 0657_claims_file_corpus_index
Create Date: 2026-11-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0658_mcp_oauth_rejected_at"
down_revision: str | Sequence[str] | None = "0657_claims_file_corpus_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mcp_user_oauth_tokens", sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("mcp_user_oauth_tokens", "rejected_at")
