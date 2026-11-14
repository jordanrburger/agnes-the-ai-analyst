"""A manager confirms a correction report about someone on their team.

Revision ID: 0568_correction_manager_confirm
Revises: 0567_directory_identity_sync
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0568_correction_manager_confirm"
down_revision: str | None = "0567_directory_identity_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE directory_corrections ADD COLUMN confirmed_by varchar, ADD COLUMN confirmed_at timestamptz")


def downgrade() -> None:
    op.execute(
        "ALTER TABLE directory_corrections DROP COLUMN IF EXISTS confirmed_at, DROP COLUMN IF EXISTS confirmed_by"
    )
