"""A name on every directory row and every directory sync row, and ``name`` as a correctable field.

Revision ID: 0582_directory_names
Revises: 0581_capability_evidence_asks

The downgrade stashes the names and the ``name`` field of the directory rows, and the corrections whose field it
rewrites to ``other``, into ``directory_downgrade_stash``, and the upgrade restores them. A correction that was
removed while the database was rolled back is skipped.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0582_directory_names"
down_revision: str | None = "0581_capability_evidence_asks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM user_org_attributes
        WHERE source NOT LIKE 'sync:%' AND (name IS NOT NULL OR filled_from ? 'name')
    ) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'name', email, to_jsonb(name) FROM user_org_attributes
        WHERE name IS NOT NULL AND source NOT LIKE 'sync:%'
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'filled_from', email, filled_from FROM user_org_attributes
        WHERE filled_from ? 'name' AND source NOT LIKE 'sync:%'
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


STASH_CORRECTION_NAMES = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM directory_corrections WHERE field = 'name') THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'correction_name', id, 'true'::jsonb FROM directory_corrections WHERE field = 'name'
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_CORRECTION_NAMES = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        UPDATE directory_corrections c SET field = 'name'
        FROM directory_downgrade_stash s
        WHERE s.field = 'correction_name' AND s.key = c.id AND c.field = 'other';
        DELETE FROM directory_downgrade_stash WHERE field = 'correction_name';
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""


RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        UPDATE user_org_attributes a SET name = s.value #>> '{}'
        FROM directory_downgrade_stash s
        WHERE s.field = 'name' AND s.key = a.email AND a.name IS NULL;
        UPDATE user_org_attributes a
        SET filled_from = COALESCE(a.filled_from, '{}'::jsonb) || jsonb_build_object('name', s.value -> 'name')
        FROM directory_downgrade_stash s
        WHERE s.field = 'filled_from' AND s.key = a.email AND s.value ? 'name'
          AND NOT COALESCE(a.filled_from ? 'name', false);
        DELETE FROM directory_downgrade_stash WHERE field IN ('name', 'filled_from');
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""


def upgrade() -> None:
    op.execute("ALTER TABLE user_org_attributes ADD COLUMN name varchar")
    op.execute("ALTER TABLE directory_sync_rows ADD COLUMN name varchar")
    op.execute(RESTORE_FROM_STASH)
    op.execute("ALTER TABLE directory_corrections DROP CONSTRAINT ck_directory_corrections_field")
    op.execute(
        "ALTER TABLE directory_corrections ADD CONSTRAINT ck_directory_corrections_field "
        "CHECK (field IN ('manager', 'unit', 'title', 'name', 'other'))"
    )
    op.execute(RESTORE_CORRECTION_NAMES)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute(STASH_CORRECTION_NAMES)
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
