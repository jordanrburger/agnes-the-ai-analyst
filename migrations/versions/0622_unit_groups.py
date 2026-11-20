"""Unit groups: access groups whose members follow a unit of the directory.

Revision ID: 0622_unit_groups
Revises: 0621_semantic_translator_version
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0622_unit_groups"
down_revision: str | None = "0621_semantic_translator_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_KINDS = "'joined', 'left', 'moved', 'manager', 'title'"
_NEW_KINDS = "'joined', 'left', 'moved', 'manager', 'title', 'group_joined', 'group_left'"


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE unit_groups (
            group_id varchar PRIMARY KEY REFERENCES user_groups (id) ON DELETE CASCADE,
            unit_path jsonb NOT NULL,
            include_below boolean NOT NULL DEFAULT true,
            created_at timestamptz NOT NULL DEFAULT now(),
            created_by varchar,
            CONSTRAINT ck_unit_groups_unit_path CHECK (
                jsonb_typeof(unit_path) = 'array' AND jsonb_array_length(unit_path) > 0
            )
        )
        """
    )
    op.execute("ALTER TABLE directory_changes DROP CONSTRAINT ck_directory_changes_kind")
    op.execute(f"ALTER TABLE directory_changes ADD CONSTRAINT ck_directory_changes_kind CHECK (kind IN ({_NEW_KINDS}))")


def downgrade() -> None:
    op.execute("DELETE FROM directory_changes WHERE kind IN ('group_joined', 'group_left')")
    op.execute("ALTER TABLE directory_changes DROP CONSTRAINT ck_directory_changes_kind")
    op.execute(f"ALTER TABLE directory_changes ADD CONSTRAINT ck_directory_changes_kind CHECK (kind IN ({_OLD_KINDS}))")
    op.execute("DELETE FROM user_group_members WHERE source = 'directory'")
    op.execute("DROP TABLE IF EXISTS unit_groups")
