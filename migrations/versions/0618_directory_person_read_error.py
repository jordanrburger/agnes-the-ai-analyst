"""The last per-person read error on a provider's row, apart from the company-wide pass columns.

Revision ID: 0618_directory_person_read_error
Revises: 0617_directory_main_source
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0618_directory_person_read_error"
down_revision: str | None = "0617_directory_main_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE org_sources ADD COLUMN person_error varchar, "
        "ADD COLUMN person_error_detail varchar, ADD COLUMN person_error_at timestamptz"
    )


def downgrade() -> None:
    op.execute(
        "ALTER TABLE org_sources DROP COLUMN IF EXISTS person_error_at, "
        "DROP COLUMN IF EXISTS person_error_detail, DROP COLUMN IF EXISTS person_error"
    )
