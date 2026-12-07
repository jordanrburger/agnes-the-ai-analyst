"""brain test item shadows: a run's copy of a real memory item it changes

Revision ID: 261207_brain_test_item_shadows
Revises: 261206_sc_redecide_purge_idx
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261207_brain_test_item_shadows"
down_revision: str | Sequence[str] | None = "261206_sc_redecide_purge_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "ix_memory_items_shadow_of"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("memory_items", sa.Column("shadow_of", sa.String(), nullable=True))
    op.create_index(
        INDEX,
        "memory_items",
        ["shadow_of", "test_run_id"],
        postgresql_where=sa.text("shadow_of IS NOT NULL"),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_index(INDEX, table_name="memory_items")
    op.drop_column("memory_items", "shadow_of")
