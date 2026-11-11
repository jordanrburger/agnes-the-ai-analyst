"""An index on users by lower(email), for the directory's case-blind matches.

Revision ID: 0527_users_lower_email_index
Revises: 0526_agent_contact_backup_only
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0527_users_lower_email_index"
down_revision: str | None = "0526_agent_contact_backup_only"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE INDEX IF NOT EXISTS ix_users_lower_email ON users (lower(email))")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_users_lower_email")
