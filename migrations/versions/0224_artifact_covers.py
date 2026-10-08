"""Artifact cover images

Revision ID: 0224_artifact_covers
Revises: 0223_mcp_source_status
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0224_artifact_covers"
down_revision: str | None = "0223_mcp_source_status"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("artifacts", sa.Column("cover_key", sa.Text(), nullable=True))
    op.add_column("artifacts", sa.Column("cover_sha256", sa.String(), nullable=True))
    op.add_column("artifacts", sa.Column("cover_updated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("artifact_versions", sa.Column("cover_key", sa.Text(), nullable=True))
    op.add_column("artifact_versions", sa.Column("cover_sha256", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("artifact_versions", "cover_sha256")
    op.drop_column("artifact_versions", "cover_key")
    op.drop_column("artifacts", "cover_updated_at")
    op.drop_column("artifacts", "cover_sha256")
    op.drop_column("artifacts", "cover_key")
