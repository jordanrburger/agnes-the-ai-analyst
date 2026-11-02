"""artifact_working_copies: draft pages of a document that is not published yet

Revision ID: 0464_artifact_working_copy_draft_pages
Revises: 0463_artifact_working_copy_page
Create Date: 2026-11-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0464_artifact_working_copy_draft_pages"
down_revision: str | Sequence[str] | None = "0463_artifact_working_copy_page"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_working_copies"
_FK = "fk_artifact_working_copies_parent"
_SHAPE = "ck_artifact_working_copies_draft_page"
_PARENT_INDEX = "ix_artifact_working_copies_parent"
_PLANNED_UNIQUE = "uq_artifact_working_copies_planned_page"


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    existing = _columns()
    if "parent_working_copy_id" not in existing:
        op.add_column(_TABLE, sa.Column("parent_working_copy_id", sa.String(), nullable=True))
        op.create_foreign_key(_FK, _TABLE, _TABLE, ["parent_working_copy_id"], ["id"], ondelete="CASCADE")
    if "position" not in existing:
        op.add_column(_TABLE, sa.Column("position", sa.Integer(), nullable=True))
    if "planned_page_id" not in existing:
        op.add_column(_TABLE, sa.Column("planned_page_id", sa.String(), nullable=True))
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_SHAPE}")
    op.execute(
        f"ALTER TABLE {_TABLE} ADD CONSTRAINT {_SHAPE} CHECK ("
        "parent_working_copy_id IS NULL OR ("
        "artifact_id IS NULL AND page_id IS NULL AND position IS NOT NULL "
        "AND planned_page_id IS NOT NULL AND parent_working_copy_id <> id))"
    )
    op.execute(
        f"CREATE INDEX IF NOT EXISTS {_PARENT_INDEX} ON {_TABLE} (parent_working_copy_id) "
        "WHERE parent_working_copy_id IS NOT NULL"
    )
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_PLANNED_UNIQUE} ON {_TABLE} (planned_page_id) "
        "WHERE planned_page_id IS NOT NULL"
    )


def downgrade() -> None:
    op.execute(f"DELETE FROM {_TABLE} WHERE parent_working_copy_id IS NOT NULL")
    op.execute(f"DROP INDEX IF EXISTS {_PLANNED_UNIQUE}")
    op.execute(f"DROP INDEX IF EXISTS {_PARENT_INDEX}")
    op.execute(f"ALTER TABLE {_TABLE} DROP CONSTRAINT IF EXISTS {_SHAPE}")
    existing = _columns()
    if "parent_working_copy_id" in existing:
        op.drop_constraint(_FK, _TABLE, type_="foreignkey")
        op.drop_column(_TABLE, "parent_working_copy_id")
    if "position" in existing:
        op.drop_column(_TABLE, "position")
    if "planned_page_id" in existing:
        op.drop_column(_TABLE, "planned_page_id")
