"""memory items: where a note came from, and when its source became private

Revision ID: 0375_memory_item_source
Revises: 0374_knowledge_repository_leases
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0375_memory_item_source"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_items", sa.Column("source_kind", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("source_ref", JSONB(), nullable=True))
    op.add_column("memory_items", sa.Column("private_source_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("memory_items", "private_source_at")
    op.drop_column("memory_items", "source_ref")
    op.drop_column("memory_items", "source_kind")
