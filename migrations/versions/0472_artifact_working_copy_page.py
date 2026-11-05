"""artifact_working_copies.page_id: a private draft can target one page of an artifact

Revision ID: 0472_artifact_working_copy_page
Revises: 0471_ops_turn_outcomes_daily
Create Date: 2026-11-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0472_artifact_working_copy_page"
down_revision: str | Sequence[str] | None = "0471_ops_turn_outcomes_daily"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_working_copies"
_OLD_UNIQUE = "uq_artifact_working_copies_artifact_owner"
_NEW_UNIQUE = "uq_artifact_working_copies_target_owner"
_PAGE_INDEX = "ix_artifact_working_copies_page"
_FK = "fk_artifact_working_copies_page"


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    if "page_id" not in _columns():
        op.add_column(_TABLE, sa.Column("page_id", sa.String(), nullable=True))
        op.create_foreign_key(_FK, _TABLE, "artifact_pages", ["page_id"], ["id"], ondelete="CASCADE")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_NEW_UNIQUE} ON {_TABLE} "
        "(artifact_id, (coalesce(page_id, 'home')), owner_user_id) WHERE artifact_id IS NOT NULL"
    )
    op.execute(f"CREATE INDEX IF NOT EXISTS {_PAGE_INDEX} ON {_TABLE} (page_id) WHERE page_id IS NOT NULL")
    op.execute(f"DROP INDEX IF EXISTS {_OLD_UNIQUE}")


def downgrade() -> None:
    op.execute(f"DELETE FROM {_TABLE} WHERE page_id IS NOT NULL")
    op.execute(
        f"CREATE UNIQUE INDEX IF NOT EXISTS {_OLD_UNIQUE} ON {_TABLE} (artifact_id, owner_user_id) "
        "WHERE artifact_id IS NOT NULL"
    )
    op.execute(f"DROP INDEX IF EXISTS {_NEW_UNIQUE}")
    op.execute(f"DROP INDEX IF EXISTS {_PAGE_INDEX}")
    if "page_id" in _columns():
        op.drop_constraint(_FK, _TABLE, type_="foreignkey")
        op.drop_column(_TABLE, "page_id")
