"""knowledge repositories: how far capture into personal memory has read

Revision ID: 0423_knowledge_repo_capture
Revises: 0422_mcp_source_instructions
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0423_knowledge_repo_capture"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("knowledge_repositories", sa.Column("capture_sha", sa.String(), nullable=True))
    op.add_column("knowledge_repository_files", sa.Column("captured_blob_sha", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("knowledge_repository_files", "captured_blob_sha")
    op.drop_column("knowledge_repositories", "capture_sha")
