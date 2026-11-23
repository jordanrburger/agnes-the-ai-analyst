"""Main source, fields held even when empty, provider ranks on their own row, removed source rows, review edits.

Revision ID: 0617_directory_main_source
Revises: 0616_directory_changes
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0617_directory_main_source"
down_revision: str | None = "0616_directory_changes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

HELD_FIELDS = "ARRAY['unit','manager_email','title','name']::text[]"
OLD_EDIT_FIELDS = "'unit','manager_email','title','name','hidden'"
NEW_EDIT_FIELDS = "'unit','manager_email','title','name','hidden','included','ignored'"
SYNC_ORDER = "ARRAY['sync:entra','sync:okta','sync:google']"

ENSURE_STASH = """
CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
    field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
)
"""

UPGRADE = (
    "ALTER TABLE org_sources ADD COLUMN main boolean NOT NULL DEFAULT false",
    "ALTER TABLE org_sources ADD COLUMN held_empty text[] NOT NULL DEFAULT '{}'::text[]",
    "ALTER TABLE org_sources ADD COLUMN removed_at timestamptz",
    "CREATE UNIQUE INDEX uq_org_sources_main ON org_sources (main) WHERE main",
    "ALTER TABLE org_sources ADD CONSTRAINT ck_org_sources_main_kind CHECK (NOT main OR kind IN ('import','scim'))",
    f"ALTER TABLE org_sources ADD CONSTRAINT ck_org_sources_held_empty CHECK (held_empty <@ {HELD_FIELDS})",
    "ALTER TABLE directory_source_rows ADD COLUMN removed_at timestamptz",
    "CREATE INDEX ix_directory_source_rows_removed ON directory_source_rows (source, removed_at) "
    "WHERE removed_at IS NOT NULL",
    "ALTER TABLE directory_admin_edits DROP CONSTRAINT IF EXISTS ck_directory_admin_edits_field",
    f"ALTER TABLE directory_admin_edits ADD CONSTRAINT ck_directory_admin_edits_field CHECK (field IN ({NEW_EDIT_FIELDS}))",
    f"""
    UPDATE org_sources o SET rank = r.n
    FROM (
        SELECT source, row_number() OVER (ORDER BY array_position({SYNC_ORDER}, source), source) AS n
        FROM org_sources WHERE kind = 'sync'
    ) r
    WHERE o.source = r.source
    """,
)

RESTORE = (
    """
    INSERT INTO org_sources
    SELECT (jsonb_populate_record(NULL::org_sources, s.value)).*
    FROM directory_downgrade_stash s
    WHERE s.field = 'w11a_removed_source'
    ON CONFLICT (source) DO NOTHING
    """,
    "UPDATE org_sources o SET main = true FROM directory_downgrade_stash s "
    "WHERE s.field = 'w11a_main' AND o.source = s.key AND o.kind IN ('import','scim') "
    "AND NOT EXISTS (SELECT 1 FROM org_sources m WHERE m.main)",
    "UPDATE org_sources o SET held_empty = ARRAY(SELECT jsonb_array_elements_text(s.value)) "
    "FROM directory_downgrade_stash s WHERE s.field = 'w11a_held_empty' AND o.source = s.key",
    "UPDATE org_sources o SET rank = (s.value #>> '{}')::integer "
    "FROM directory_downgrade_stash s WHERE s.field = 'w11a_sync_rank' AND o.source = s.key AND o.kind = 'sync'",
    """
    INSERT INTO directory_source_rows
    SELECT (jsonb_populate_record(NULL::directory_source_rows, s.value)).*
    FROM directory_downgrade_stash s
    WHERE s.field = 'w11a_removed_row'
      AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source')
      AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = s.value ->> 'person_id')
    ON CONFLICT (source, person_id) DO UPDATE SET removed_at = EXCLUDED.removed_at
    """,
    """
    INSERT INTO directory_admin_edits
    SELECT (jsonb_populate_record(NULL::directory_admin_edits, s.value)).*
    FROM directory_downgrade_stash s
    WHERE s.field = 'w11a_edit'
      AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = s.value ->> 'person_id')
    ON CONFLICT (person_id, field) DO NOTHING
    """,
    "DELETE FROM directory_downgrade_stash WHERE field IN "
    "('w11a_main', 'w11a_held_empty', 'w11a_sync_rank', 'w11a_removed_source', 'w11a_removed_row', 'w11a_edit')",
)

STASH = (
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_removed_source', o.source, to_jsonb(o) FROM org_sources o WHERE o.removed_at IS NOT NULL "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_main', source, to_jsonb(main) FROM org_sources WHERE main "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_held_empty', source, to_jsonb(held_empty) FROM org_sources WHERE cardinality(held_empty) > 0 "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_sync_rank', source, to_jsonb(rank) FROM org_sources WHERE kind = 'sync' AND rank IS NOT NULL "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_removed_row', r.source || '|' || r.person_id, to_jsonb(r) "
    "FROM directory_source_rows r WHERE r.removed_at IS NOT NULL "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
    "INSERT INTO directory_downgrade_stash (field, key, value) "
    "SELECT 'w11a_edit', e.person_id || '|' || e.field, to_jsonb(e) "
    "FROM directory_admin_edits e WHERE e.field IN ('included','ignored') "
    "ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value",
)

DOWNGRADE = (
    "DELETE FROM directory_admin_edits WHERE field IN ('included','ignored')",
    "ALTER TABLE directory_admin_edits DROP CONSTRAINT IF EXISTS ck_directory_admin_edits_field",
    f"ALTER TABLE directory_admin_edits ADD CONSTRAINT ck_directory_admin_edits_field CHECK (field IN ({OLD_EDIT_FIELDS}))",
    "DELETE FROM directory_source_rows WHERE removed_at IS NOT NULL",
    "DROP INDEX IF EXISTS ix_directory_source_rows_removed",
    "ALTER TABLE directory_source_rows DROP COLUMN IF EXISTS removed_at",
    "UPDATE org_sources SET rank = NULL WHERE kind = 'sync'",
    "DELETE FROM org_sources WHERE removed_at IS NOT NULL",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS removed_at",
    "ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_held_empty",
    "ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_main_kind",
    "DROP INDEX IF EXISTS uq_org_sources_main",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS held_empty",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS main",
)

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
    for statement in UPGRADE:
        op.execute(statement)
    op.execute(ENSURE_STASH)
    for statement in RESTORE:
        op.execute(statement)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(ENSURE_STASH)
    for statement in STASH:
        op.execute(statement)
    for statement in DOWNGRADE:
        op.execute(statement)
    op.execute(DROP_STASH_IF_EMPTY)
