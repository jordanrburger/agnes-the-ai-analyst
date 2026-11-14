"""Directory source kinds for HR systems and SCIM, richer source rows, SCIM resources, webhook events.

Revision ID: 0568_directory_source_kinds
Revises: 0567_directory_identity_sync
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0568_directory_source_kinds"
down_revision: str | None = "0567_directory_identity_sync"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KINDS = (
    "import",
    "admin",
    "sync",
    "hris:workday",
    "hris:personio",
    "scim",
    "idp:entra",
    "idp:okta",
    "idp:google",
    "file",
    "api",
    "job",
)
OLD_KINDS = ("import", "admin", "sync")
OLD_IDENTITY_KINDS = ("email", "alias", "entra", "okta", "google", "employee_id", "external")
NEW_IDENTITY_KINDS = (*OLD_IDENTITY_KINDS, "workday", "personio", "scim")
HR_KINDS = ("hris:workday", "hris:personio", "scim")


def _quoted(values: Sequence[str]) -> str:
    return ", ".join("'" + v + "'" for v in values)


UPGRADE = (
    "ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_kind",
    f"ALTER TABLE org_sources ADD CONSTRAINT ck_org_sources_kind CHECK (kind IN ({_quoted(KINDS)}))",
    "ALTER TABLE org_sources ADD COLUMN config_ref varchar",
    "ALTER TABLE org_sources ADD COLUMN webhook_id varchar",
    "ALTER TABLE org_sources ADD COLUMN webhook_registered_at timestamptz",
    "ALTER TABLE org_sources ADD COLUMN last_event_at timestamptz",
    "ALTER TABLE org_sources ADD COLUMN last_ping_at timestamptz",
    "ALTER TABLE org_sources ADD COLUMN last_check_at timestamptz",
    "ALTER TABLE directory_source_rows ADD COLUMN external_ids jsonb NOT NULL DEFAULT '{}'::jsonb",
    "ALTER TABLE directory_source_rows ADD COLUMN employment_status varchar",
    "ALTER TABLE directory_source_rows ADD COLUMN start_date date",
    "ALTER TABLE directory_source_rows ADD COLUMN end_date date",
    "ALTER TABLE directory_source_rows ADD CONSTRAINT ck_directory_source_rows_employment_status "
    "CHECK (employment_status IS NULL OR employment_status IN ('active','leave','terminated','future'))",
    "ALTER TABLE directory_identities DROP CONSTRAINT IF EXISTS ck_directory_identities_kind",
    "ALTER TABLE directory_identities ADD CONSTRAINT ck_directory_identities_kind "
    f"CHECK (kind IN ({_quoted(NEW_IDENTITY_KINDS)}))",
    """CREATE TABLE directory_scim_resources (
        source varchar NOT NULL REFERENCES org_sources (source) ON DELETE CASCADE,
        scim_id uuid NOT NULL,
        person_id varchar NOT NULL REFERENCES directory_people (id) ON DELETE CASCADE,
        external_id varchar,
        user_name varchar NOT NULL,
        active boolean NOT NULL DEFAULT true,
        meta_version integer NOT NULL DEFAULT 1,
        raw jsonb NOT NULL DEFAULT '{}'::jsonb,
        created_at timestamptz NOT NULL DEFAULT now(),
        updated_at timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (source, scim_id)
    )""",
    "CREATE UNIQUE INDEX uq_directory_scim_resources_user_name ON directory_scim_resources (source, lower(user_name))",
    "CREATE INDEX ix_directory_scim_resources_person_id ON directory_scim_resources (person_id)",
    "CREATE INDEX ix_directory_scim_resources_external_id ON directory_scim_resources (source, external_id)",
    """CREATE TABLE directory_source_events (
        source varchar NOT NULL REFERENCES org_sources (source) ON DELETE CASCADE,
        body_sha256 varchar NOT NULL,
        event_name varchar NOT NULL,
        occurred_at timestamptz,
        person_ref varchar,
        key_ids varchar,
        received_at timestamptz NOT NULL DEFAULT now(),
        outcome varchar NOT NULL,
        duplicate_count integer NOT NULL DEFAULT 0,
        PRIMARY KEY (source, body_sha256),
        CONSTRAINT ck_directory_source_events_outcome CHECK (outcome IN ('accepted','duplicate','ignored'))
    )""",
    "CREATE INDEX ix_directory_source_events_received_at ON directory_source_events (received_at)",
)

REMOVE_HR_SOURCES = f"""
CREATE TEMP TABLE _w3b_affected ON COMMIT DROP AS
SELECT DISTINCT r.person_id FROM directory_source_rows r
JOIN org_sources o ON o.source = r.source WHERE o.kind IN ({_quoted(HR_KINDS)});
CREATE TEMP TABLE _w3b_sources ON COMMIT DROP AS
SELECT source FROM org_sources WHERE kind IN ({_quoted(HR_KINDS)});
DELETE FROM directory_source_rows WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM directory_unmatched WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM org_sources WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM directory_identities WHERE kind IN ('workday', 'personio', 'scim')
"""

DROP_ORPHANS = """
DELETE FROM directory_people p
WHERE p.id IN (SELECT person_id FROM _w3b_affected)
  AND NOT EXISTS (SELECT 1 FROM directory_source_rows r WHERE r.person_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM directory_sync_rows r WHERE r.person_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM directory_admin_edits e WHERE e.person_id = p.id)
  AND p.user_id IS NULL
"""

DOWNGRADE = (
    "DROP TABLE IF EXISTS directory_source_events",
    "DROP TABLE IF EXISTS directory_scim_resources",
    "ALTER TABLE directory_identities DROP CONSTRAINT IF EXISTS ck_directory_identities_kind",
    "ALTER TABLE directory_identities ADD CONSTRAINT ck_directory_identities_kind "
    f"CHECK (kind IN ({_quoted(OLD_IDENTITY_KINDS)}))",
    "ALTER TABLE directory_source_rows DROP CONSTRAINT IF EXISTS ck_directory_source_rows_employment_status",
    "ALTER TABLE directory_source_rows DROP COLUMN IF EXISTS end_date",
    "ALTER TABLE directory_source_rows DROP COLUMN IF EXISTS start_date",
    "ALTER TABLE directory_source_rows DROP COLUMN IF EXISTS employment_status",
    "ALTER TABLE directory_source_rows DROP COLUMN IF EXISTS external_ids",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS last_check_at",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS last_ping_at",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS last_event_at",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS webhook_registered_at",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS webhook_id",
    "ALTER TABLE org_sources DROP COLUMN IF EXISTS config_ref",
    "ALTER TABLE org_sources DROP CONSTRAINT IF EXISTS ck_org_sources_kind",
    f"ALTER TABLE org_sources ADD CONSTRAINT ck_org_sources_kind CHECK (kind IN ({_quoted(OLD_KINDS)}))",
)


def _run(script: str) -> None:
    for statement in script.split(";\n"):
        if statement.strip():
            op.execute(statement)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)


def downgrade() -> None:
    from src.directory.derive import derive, lock_all

    conn = op.get_bind()
    lock_all(conn)
    _run(REMOVE_HR_SOURCES)
    affected = [r[0] for r in conn.exec_driver_sql("SELECT person_id FROM _w3b_affected").all()]
    derive(conn, affected, locked=True)
    op.execute(DROP_ORPHANS)
    for statement in DOWNGRADE:
        op.execute(statement)
