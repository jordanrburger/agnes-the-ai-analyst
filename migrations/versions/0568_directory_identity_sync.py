"""Identity sync: manager id, aliases, account status and photo etag on sync rows, sweep cursor, unmatched queue.

Revision ID: 0568_directory_identity_sync
Revises: 0567_directory_imports
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0568_directory_identity_sync"
down_revision: str | None = "0567_directory_imports"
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

DOWNGRADE = (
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


def downgrade() -> None:
    for statement in DOWNGRADE:
        op.execute(statement)
