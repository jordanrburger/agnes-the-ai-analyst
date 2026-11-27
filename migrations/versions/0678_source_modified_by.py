"""corpus_file_sources.source_modified_by: who made the source revision stored in source_modified_at.

Revision ID: 0678_source_modified_by
Revises: 0677_brain_conflict_comments
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0678_source_modified_by"
down_revision: str | Sequence[str] | None = "0677_brain_conflict_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("corpus_file_sources", sa.Column("source_modified_by", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("corpus_file_sources", "source_modified_by")
