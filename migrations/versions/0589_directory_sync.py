from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0589_directory_sync"
down_revision: str | None = "0588_agent_units_capabilities"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


RENAME_RESERVED_IMPORTS = """
DO $$
DECLARE
    old_name varchar;
    new_name varchar;
    n integer;
BEGIN
    FOR old_name IN
        SELECT source FROM org_sources
        WHERE kind = 'import' AND (source = 'admin' OR source LIKE 'sync:%') ORDER BY source
    LOOP
        new_name := 'import-' || old_name;
        n := 1;
        WHILE EXISTS (SELECT 1 FROM org_sources WHERE source = new_name) LOOP
            n := n + 1;
            new_name := 'import-' || old_name || '-' || n;
        END LOOP;
        INSERT INTO org_sources
            (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, renamed_from)
        SELECT new_name, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, old_name
        FROM org_sources WHERE source = old_name;
        UPDATE user_org_attributes SET source = new_name WHERE source = old_name;
        DELETE FROM org_sources WHERE source = old_name;
    END LOOP;
END $$
"""


MOVE_ADMIN_EDITS = """
DO $$
DECLARE
    new_name varchar;
    n integer;
BEGIN
    IF EXISTS (SELECT 1 FROM org_sources WHERE source = 'admin' AND kind = 'admin') THEN
        new_name := 'admin-edits';
        n := 1;
        WHILE EXISTS (SELECT 1 FROM org_sources WHERE source = new_name) LOOP
            n := n + 1;
            new_name := 'admin-edits-' || n;
        END LOOP;
        INSERT INTO org_sources
            (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
        SELECT new_name, generated_at, imported_at, 'migration:directory_sync:downgrade',
               row_count, matched_count, unmatched_count
        FROM org_sources WHERE source = 'admin';
        UPDATE user_org_attributes SET source = new_name WHERE source = 'admin';
        DELETE FROM org_sources WHERE source = 'admin';
    END IF;
END $$
"""


RESTORE_ADMIN_EDITS = """
DO $$
DECLARE
    edits varchar;
BEGIN
    FOR edits IN
        SELECT source FROM org_sources
        WHERE kind = 'import' AND source LIKE 'admin-edits%'
          AND imported_by ~ '^migration:([0-9]{4}_)?directory_sync:downgrade$'
        ORDER BY source
    LOOP
        IF NOT EXISTS (SELECT 1 FROM org_sources WHERE source = 'admin') THEN
            INSERT INTO org_sources
                (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count, kind)
            SELECT 'admin', generated_at, imported_at, NULL, row_count, matched_count, unmatched_count, 'admin'
            FROM org_sources WHERE source = edits;
        END IF;
        UPDATE user_org_attributes SET source = 'admin' WHERE source = edits;
        DELETE FROM org_sources WHERE source = edits;
    END LOOP;
END $$
"""


RESTORE_RESERVED_IMPORTS = """
DO $$
DECLARE
    renamed varchar;
    original varchar;
BEGIN
    FOR renamed, original IN
        SELECT source, renamed_from FROM org_sources WHERE renamed_from IS NOT NULL ORDER BY source
    LOOP
        CONTINUE WHEN EXISTS (SELECT 1 FROM org_sources WHERE source = original);
        INSERT INTO org_sources
            (source, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count)
        SELECT original, generated_at, imported_at, imported_by, row_count, matched_count, unmatched_count
        FROM org_sources WHERE source = renamed;
        UPDATE user_org_attributes SET source = original WHERE source = renamed;
        DELETE FROM org_sources WHERE source = renamed;
    END LOOP;
END $$
"""


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM user_org_attributes WHERE filled_from IS NOT NULL AND source NOT LIKE 'sync:%')
       OR EXISTS (SELECT 1 FROM org_sources WHERE renamed_from IS NOT NULL) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'filled_from', email, filled_from FROM user_org_attributes
        WHERE filled_from IS NOT NULL AND source NOT LIKE 'sync:%'
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'renamed_from', source, to_jsonb(renamed_from) FROM org_sources
        WHERE renamed_from IS NOT NULL
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_RENAMES_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        UPDATE org_sources o SET renamed_from = s.value #>> '{}'
        FROM directory_downgrade_stash s
        WHERE s.field = 'renamed_from' AND s.key = o.source AND o.renamed_from IS NULL;
        DELETE FROM directory_downgrade_stash WHERE field = 'renamed_from';
    END IF;
END $$
"""


RESTORE_PINS_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        UPDATE user_org_attributes a SET filled_from = s.value
        FROM directory_downgrade_stash s
        WHERE s.field = 'filled_from' AND s.key = a.email AND a.filled_from IS NULL;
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
    op.execute(
        "ALTER TABLE org_sources ADD COLUMN IF NOT EXISTS kind varchar NOT NULL DEFAULT 'import', "
        "ADD COLUMN IF NOT EXISTS last_error varchar, "
        "ADD COLUMN IF NOT EXISTS last_error_at timestamptz, "
        "ADD COLUMN IF NOT EXISTS missing_scope varchar, "
        "ADD COLUMN IF NOT EXISTS renamed_from varchar"
    )
    op.execute(RENAME_RESERVED_IMPORTS)
    op.execute(RESTORE_RENAMES_FROM_STASH)
    op.execute("UPDATE org_sources SET kind = 'admin' WHERE source = 'admin'")
    op.execute("ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_kind")
    op.execute("ALTER TABLE org_sources ADD CONSTRAINT ck_org_sources_kind CHECK (kind IN ('import','admin','sync'))")
    op.execute(RESTORE_ADMIN_EDITS)
    op.execute("ALTER TABLE user_org_attributes ADD COLUMN IF NOT EXISTS filled_from jsonb")
    op.execute(RESTORE_PINS_FROM_STASH)
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS directory_sync_rows (
            source varchar NOT NULL REFERENCES org_sources (source) ON DELETE CASCADE,
            email varchar NOT NULL,
            user_id varchar REFERENCES users (id) ON DELETE SET NULL,
            external_id varchar,
            unit varchar,
            unit_path jsonb,
            manager_email varchar,
            title varchar,
            reported_at timestamptz NOT NULL DEFAULT now(),
            stale_since timestamptz,
            PRIMARY KEY (source, email)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS ix_directory_sync_rows_email ON directory_sync_rows (email)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_directory_sync_rows_source_stale ON directory_sync_rows (source, stale_since)"
    )
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute("ALTER TABLE org_sources ADD COLUMN IF NOT EXISTS kind varchar NOT NULL DEFAULT 'import'")
    op.execute("ALTER TABLE org_sources ADD COLUMN IF NOT EXISTS renamed_from varchar")
    op.execute("DROP INDEX IF EXISTS ix_directory_sync_rows_source_stale")
    op.execute("DROP INDEX IF EXISTS ix_directory_sync_rows_email")
    op.execute("DROP TABLE IF EXISTS directory_sync_rows")
    op.execute("ALTER TABLE user_org_attributes DROP COLUMN IF EXISTS filled_from")
    op.execute("DELETE FROM user_org_attributes WHERE source LIKE 'sync:%'")
    op.execute("DELETE FROM org_sources WHERE kind = 'sync'")
    op.execute("ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_kind")
    op.execute(MOVE_ADMIN_EDITS)
    op.execute(RESTORE_RESERVED_IMPORTS)
    op.execute(
        "ALTER TABLE org_sources DROP COLUMN IF EXISTS renamed_from, "
        "DROP COLUMN IF EXISTS missing_scope, "
        "DROP COLUMN IF EXISTS last_error_at, "
        "DROP COLUMN IF EXISTS last_error, "
        "DROP COLUMN IF EXISTS kind"
    )
