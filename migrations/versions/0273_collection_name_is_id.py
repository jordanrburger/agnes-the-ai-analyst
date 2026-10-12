"""collection table registrations use the physical table id as their name

Revision ID: 0273_collection_name_is_id
Revises: 0272_memory_open_questions
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0273_collection_name_is_id"
down_revision: str | Sequence[str] | None = "0272_memory_open_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """UPDATE table_registry AS t
               SET name = t.id
               WHERE t.source_type = 'collection'
                 AND t.name <> t.id
                 AND NOT EXISTS (
                     SELECT 1 FROM table_registry o WHERE o.name = t.id AND o.id <> t.id
                 )"""
        )
    )


def downgrade() -> None:
    pass
