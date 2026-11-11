"""An Agent Contact made only by naming a backup.

Revision ID: 0526_agent_contact_backup_only
Revises: 0525_directory_sync
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0526_agent_contact_backup_only"
down_revision: str | None = "0525_directory_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_contacts ADD COLUMN added_as_contact boolean NOT NULL DEFAULT true")


def downgrade() -> None:
    op.execute("ALTER TABLE agent_contacts DROP COLUMN IF EXISTS added_as_contact")
