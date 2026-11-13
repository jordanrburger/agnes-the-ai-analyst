"""A name on every directory row and every directory sync row, and ``name`` as a correctable field.

Revision ID: 0551_directory_names
Revises: 0550_capability_evidence_asks
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0551_directory_names"
down_revision: str | None = "0550_capability_evidence_asks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE user_org_attributes ADD COLUMN name varchar")
    op.execute("ALTER TABLE directory_sync_rows ADD COLUMN name varchar")
    op.execute("ALTER TABLE directory_corrections DROP CONSTRAINT ck_directory_corrections_field")
    op.execute(
        "ALTER TABLE directory_corrections ADD CONSTRAINT ck_directory_corrections_field "
        "CHECK (field IN ('manager', 'unit', 'title', 'name', 'other'))"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE directory_corrections DROP CONSTRAINT ck_directory_corrections_field")
    op.execute("UPDATE directory_corrections SET field = 'other' WHERE field = 'name'")
    op.execute(
        "ALTER TABLE directory_corrections ADD CONSTRAINT ck_directory_corrections_field "
        "CHECK (field IN ('manager', 'unit', 'title', 'other'))"
    )
    op.execute(
        "UPDATE user_org_attributes SET filled_from = NULLIF(filled_from - 'name', '{}'::jsonb) "
        "WHERE filled_from ? 'name'"
    )
    op.execute("ALTER TABLE directory_sync_rows DROP COLUMN name")
    op.execute("ALTER TABLE user_org_attributes DROP COLUMN name")
