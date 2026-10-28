"""corpus_file_sources.source_modified_at: the source system's last-modified time for each file.

Revision ID: 0430_source_modified_at
Revises: 0429_workflow_activation_note
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0430_source_modified_at"
down_revision: str | Sequence[str] | None = "0429_workflow_activation_note"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("corpus_file_sources", sa.Column("source_modified_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("corpus_file_sources", "source_modified_at")
