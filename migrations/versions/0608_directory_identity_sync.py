"""Identity sync: manager id, aliases, account status and photo etag on sync rows, sweep cursor, unmatched queue.

Revision ID: 0608_directory_identity_sync
Revises: 0607_directory_imports
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0608_directory_identity_sync"
down_revision: str | None = "0607_directory_imports"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


UPGRADE = (
    "ALTER TABLE directory_sync_rows ADD COLUMN manager_external_id varchar",
    "ALTER TABLE directory_sync_rows ADD COLUMN aliases text[] NOT NULL DEFAULT '{}'::text[]",
    "ALTER TABLE directory_sync_rows ADD COLUMN account_status varchar NOT NULL DEFAULT 'active'",
    "ALTER TABLE directory_sync_rows ADD COLUMN photo_etag varchar",
    "ALTER TABLE directory_sync_rows ADD CONSTRAINT ck_directory_sync_rows_account_status "
    "CHECK (account_status IN ('active','suspended','disabled','deleted'))",
    "CREATE INDEX ix_directory_sync_rows_external_id ON directory_sync_rows (external_id)",
    "ALTER TABLE org_sources ADD COLUMN sync_cursor text",
    "ALTER TABLE org_sources ADD COLUMN last_sweep_at timestamptz",
    "ALTER TABLE org_sources ADD COLUMN last_error_detail varchar",
    """CREATE TABLE directory_unmatched (
        id varchar PRIMARY KEY,
        source varchar NOT NULL REFERENCES org_sources (source) ON DELETE CASCADE,
        external_id varchar NOT NULL,
        email varchar NOT NULL,
        name varchar,
        reason varchar NOT NULL,
        candidates jsonb NOT NULL DEFAULT '[]'::jsonb,
        profile jsonb NOT NULL DEFAULT '{}'::jsonb,
        person_id varchar REFERENCES directory_people (id) ON DELETE SET NULL,
        first_seen_at timestamptz NOT NULL DEFAULT now(),
        last_seen_at timestamptz NOT NULL DEFAULT now(),
        CONSTRAINT uq_directory_unmatched_source_external UNIQUE (source, external_id)
    )""",
    "CREATE INDEX ix_directory_unmatched_person_id ON directory_unmatched (person_id)",
    """INSERT INTO directory_identities (person_id, kind, value, source)
       SELECT DISTINCT ON (split_part(r.source, ':', 2), lower(r.external_id))
              r.person_id, split_part(r.source, ':', 2), r.external_id, r.source
       FROM directory_sync_rows r
       WHERE r.person_id IS NOT NULL AND r.external_id IS NOT NULL AND r.source IN ('sync:entra', 'sync:okta')
       ORDER BY split_part(r.source, ':', 2), lower(r.external_id), r.reported_at DESC
       ON CONFLICT DO NOTHING""",
)

PHOTOS = """CREATE TABLE directory_photos (
        person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
        provider varchar NOT NULL,
        etag varchar,
        content_type varchar,
        content bytea,
        fetched_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (person_id, provider),
        CONSTRAINT ck_directory_photos_provider CHECK (provider IN ('entra','google'))
    )"""

STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM directory_unmatched WHERE person_id IS NOT NULL)
       OR EXISTS (SELECT 1 FROM directory_identities WHERE kind = 'alias' AND (source IS NULL OR source = 'admin')) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'unmatched', u.id, to_jsonb(u) FROM directory_unmatched u WHERE u.person_id IS NOT NULL
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'admin_alias', i.person_id || '|' || lower(i.value), to_jsonb(i)
        FROM directory_identities i WHERE i.kind = 'alias' AND (i.source IS NULL OR i.source = 'admin')
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""

RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO directory_unmatched
            (id, source, external_id, email, name, reason, candidates, profile, person_id, first_seen_at, last_seen_at)
        SELECT s.value ->> 'id', s.value ->> 'source', s.value ->> 'external_id', s.value ->> 'email',
               s.value ->> 'name', s.value ->> 'reason', COALESCE(s.value -> 'candidates', '[]'::jsonb),
               COALESCE(s.value -> 'profile', '{}'::jsonb), s.value ->> 'person_id',
               (s.value ->> 'first_seen_at')::timestamptz, (s.value ->> 'last_seen_at')::timestamptz
        FROM directory_downgrade_stash s
        WHERE s.field = 'unmatched'
          AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source')
          AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = s.value ->> 'person_id')
        ON CONFLICT (source, external_id) DO UPDATE SET person_id = EXCLUDED.person_id;
        INSERT INTO directory_identities (person_id, kind, value, source, created_at)
        SELECT s.value ->> 'person_id', 'alias', s.value ->> 'value', s.value ->> 'source',
               COALESCE((s.value ->> 'created_at')::timestamptz, now())
        FROM directory_downgrade_stash s
        WHERE s.field = 'admin_alias'
          AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = s.value ->> 'person_id')
        ON CONFLICT DO NOTHING;
        DELETE FROM directory_downgrade_stash WHERE field IN ('unmatched', 'admin_alias');
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""

DOWNGRADE = (
    "DROP TABLE IF EXISTS directory_photos",
    "DROP TABLE IF EXISTS directory_unmatched",
    "DROP INDEX IF EXISTS ix_directory_sync_rows_external_id",
    "ALTER TABLE directory_sync_rows DROP CONSTRAINT IF EXISTS ck_directory_sync_rows_account_status",
    "ALTER TABLE directory_sync_rows DROP COLUMN IF EXISTS photo_etag",
    "ALTER TABLE directory_sync_rows DROP COLUMN IF EXISTS account_status",
    "ALTER TABLE directory_sync_rows DROP COLUMN IF EXISTS aliases",
    "ALTER TABLE directory_sync_rows DROP COLUMN IF EXISTS manager_external_id",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS last_error_detail",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS last_sweep_at",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS sync_cursor",
)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)
    op.execute(PHOTOS)
    op.execute(RESTORE_FROM_STASH)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    for statement in DOWNGRADE:
        op.execute(statement)
