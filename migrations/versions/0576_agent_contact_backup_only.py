"""An Agent Contact made only by naming a backup.

Revision ID: 0576_agent_contact_backup_only
Revises: 0575_directory_sync

The downgrade stashes the contacts that were made only by naming a backup into ``directory_downgrade_stash``, and
the upgrade restores the flag. A contact that was removed while the database was rolled back is skipped.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0576_agent_contact_backup_only"
down_revision: str | None = "0575_directory_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM agent_contacts WHERE NOT added_as_contact) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'agent_contact_backup_only', agent_id || ':' || user_id, 'true'::jsonb FROM agent_contacts
        WHERE NOT added_as_contact
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        UPDATE agent_contacts c SET added_as_contact = false
        FROM directory_downgrade_stash s
        WHERE s.field = 'agent_contact_backup_only' AND s.key = c.agent_id || ':' || c.user_id;
        DELETE FROM directory_downgrade_stash WHERE field = 'agent_contact_backup_only';
    END IF;
END $$
"""


DROP_STASH_IF_EMPTY = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE agent_contacts ADD COLUMN added_as_contact boolean NOT NULL DEFAULT true")
    op.execute(RESTORE_FROM_STASH)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute("ALTER TABLE agent_contacts DROP COLUMN IF EXISTS added_as_contact")
