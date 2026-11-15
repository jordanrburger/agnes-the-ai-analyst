"""Directory source kinds for HR systems and SCIM, richer source rows, SCIM resources, webhook events.

Revision ID: 0570_directory_source_kinds
Revises: 0569_directory_identity_sync
"""

from __future__ import annotations

import importlib.util
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op

revision: str = "0570_directory_source_kinds"
down_revision: str | None = "0569_directory_identity_sync"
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
VENDOR_IDENTITY_KINDS = ("workday", "personio", "scim")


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
    "ALTER TABLE directory_identities ADD CONSTRAINT ck_directory_identities_vendor_source "
    f"CHECK (kind NOT IN ({_quoted(VENDOR_IDENTITY_KINDS)}) OR source IS NOT NULL)",
    "ALTER TABLE directory_identities DROP CONSTRAINT IF EXISTS directory_identities_pkey",
    "ALTER TABLE directory_identities ADD COLUMN id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY",
    "DROP INDEX IF EXISTS uq_directory_identities_kind_value",
    "CREATE UNIQUE INDEX uq_directory_identities_kind_value ON directory_identities (kind, lower(value)) "
    f"WHERE NOT (kind IN ({_quoted(VENDOR_IDENTITY_KINDS)}))",
    "CREATE UNIQUE INDEX uq_directory_identities_vendor_source_value "
    "ON directory_identities (kind, source, lower(value)) "
    f"WHERE kind IN ({_quoted(VENDOR_IDENTITY_KINDS)})",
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

ENSURE_STASH = """
CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
    field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
)
"""

_HR_SOURCES = f"SELECT source FROM org_sources WHERE kind IN ({_quoted(HR_KINDS)})"

STASH_HR = f"""
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_source', o.source, to_jsonb(o) FROM org_sources o WHERE o.kind IN ({_quoted(HR_KINDS)})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_source_row', r.source || '|' || r.person_id, to_jsonb(r)
FROM directory_source_rows r WHERE r.source IN ({_HR_SOURCES})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_unmatched', u.id, to_jsonb(u) FROM directory_unmatched u WHERE u.source IN ({_HR_SOURCES})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_scim', c.source || '|' || c.scim_id::text, to_jsonb(c)
FROM directory_scim_resources c WHERE c.source IN ({_HR_SOURCES})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_event', e.source || '|' || e.body_sha256, to_jsonb(e)
FROM directory_source_events e WHERE e.source IN ({_HR_SOURCES})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_identity', i.person_id || '|' || i.kind || '|' || COALESCE(i.source, '') || '|' || i.value, to_jsonb(i)
FROM directory_identities i WHERE i.kind IN ({_quoted(VENDOR_IDENTITY_KINDS)})
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value
"""

REMOVE_HR_SOURCES = f"""
CREATE TEMP TABLE _w3b_affected AS
SELECT DISTINCT r.person_id FROM directory_source_rows r
JOIN org_sources o ON o.source = r.source WHERE o.kind IN ({_quoted(HR_KINDS)});
CREATE TEMP TABLE _w3b_sources AS
SELECT source FROM org_sources WHERE kind IN ({_quoted(HR_KINDS)});
DELETE FROM directory_source_rows WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM directory_unmatched WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM org_sources WHERE source IN (SELECT source FROM _w3b_sources);
DELETE FROM directory_identities WHERE kind IN ({_quoted(VENDOR_IDENTITY_KINDS)})
"""

FIND_ORPHANS = """
CREATE TEMP TABLE _w3b_orphans AS
SELECT p.id FROM directory_people p
WHERE p.id IN (SELECT person_id FROM _w3b_affected)
  AND NOT EXISTS (SELECT 1 FROM directory_source_rows r WHERE r.person_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM directory_sync_rows r WHERE r.person_id = p.id)
  AND NOT EXISTS (SELECT 1 FROM directory_admin_edits e WHERE e.person_id = p.id)
  AND p.user_id IS NULL
"""

STASH_ORPHANS = """
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_person', p.id, to_jsonb(p) FROM directory_people p WHERE p.id IN (SELECT id FROM _w3b_orphans)
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value;
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'w3b_identity', i.person_id || '|' || i.kind || '|' || COALESCE(i.source, '') || '|' || i.value, to_jsonb(i)
FROM directory_identities i WHERE i.person_id IN (SELECT id FROM _w3b_orphans)
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value
"""

DROP_ORPHANS = "DELETE FROM directory_people WHERE id IN (SELECT id FROM _w3b_orphans)"

DROP_TEMP = """
DROP TABLE IF EXISTS _w3b_orphans;
DROP TABLE IF EXISTS _w3b_affected;
DROP TABLE IF EXISTS _w3b_sources
"""

DOWNGRADE = (
    "DROP TABLE IF EXISTS directory_source_events",
    "DROP TABLE IF EXISTS directory_scim_resources",
    "DROP INDEX IF EXISTS uq_directory_identities_vendor_source_value",
    "DROP INDEX IF EXISTS uq_directory_identities_kind_value",
    "ALTER TABLE directory_identities DROP CONSTRAINT IF EXISTS ck_directory_identities_vendor_source",
    "CREATE UNIQUE INDEX uq_directory_identities_kind_value ON directory_identities (kind, lower(value))",
    "ALTER TABLE directory_identities DROP COLUMN IF EXISTS id",
    "ALTER TABLE directory_identities ADD PRIMARY KEY (person_id, kind, value)",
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

MAP_PEOPLE = """
CREATE TEMP TABLE _w3b_map AS
SELECT s.key AS old_id,
       COALESCE(
           (SELECT p.id FROM directory_people p WHERE p.id = s.key),
           (SELECT p.id FROM directory_people p WHERE lower(p.primary_email) = lower(s.value ->> 'primary_email')),
           s.key
       ) AS new_id
FROM directory_downgrade_stash s WHERE s.field = 'w3b_person'
"""

RESTORE_PEOPLE = """
INSERT INTO directory_people (id, primary_email, user_id, status, departed_at, created_at)
SELECT r.id, r.primary_email, (SELECT u.id FROM users u WHERE u.id = r.user_id), r.status, r.departed_at, r.created_at
FROM directory_downgrade_stash s, LATERAL jsonb_populate_record(NULL::directory_people, s.value) r
WHERE s.field = 'w3b_person'
  AND NOT EXISTS (SELECT 1 FROM directory_people p WHERE p.id = r.id)
  AND NOT EXISTS (SELECT 1 FROM directory_people p WHERE lower(p.primary_email) = lower(r.primary_email))
"""

RESTORE_SOURCES = """
INSERT INTO org_sources
SELECT (jsonb_populate_record(NULL::org_sources, s.value)).*
FROM directory_downgrade_stash s WHERE s.field = 'w3b_source'
ON CONFLICT (source) DO NOTHING
"""

RESTORE_ROWS = f"""
INSERT INTO directory_identities (person_id, kind, value, source, created_at)
SELECT COALESCE(m.new_id, r.person_id), r.kind, r.value, r.source, r.created_at
FROM directory_downgrade_stash s, LATERAL jsonb_populate_record(NULL::directory_identities, s.value) r
LEFT JOIN _w3b_map m ON m.old_id = r.person_id
WHERE s.field = 'w3b_identity'
  AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = COALESCE(m.new_id, r.person_id))
ON CONFLICT DO NOTHING;
INSERT INTO directory_source_rows
SELECT (jsonb_populate_record(NULL::directory_source_rows, jsonb_set(s.value, '{{person_id}}', to_jsonb(
           COALESCE(m.new_id, s.value ->> 'person_id'))))).*
FROM directory_downgrade_stash s
LEFT JOIN _w3b_map m ON m.old_id = s.value ->> 'person_id'
WHERE s.field = 'w3b_source_row'
  AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source' AND o.kind IN ({_quoted(HR_KINDS)}))
  AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = COALESCE(m.new_id, s.value ->> 'person_id'))
ON CONFLICT DO NOTHING;
INSERT INTO directory_scim_resources
SELECT (jsonb_populate_record(NULL::directory_scim_resources, jsonb_set(s.value, '{{person_id}}', to_jsonb(
           COALESCE(m.new_id, s.value ->> 'person_id'))))).*
FROM directory_downgrade_stash s
LEFT JOIN _w3b_map m ON m.old_id = s.value ->> 'person_id'
WHERE s.field = 'w3b_scim'
  AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source')
  AND EXISTS (SELECT 1 FROM directory_people p WHERE p.id = COALESCE(m.new_id, s.value ->> 'person_id'))
ON CONFLICT DO NOTHING;
INSERT INTO directory_unmatched
SELECT (jsonb_populate_record(NULL::directory_unmatched, jsonb_set(s.value, '{{person_id}}', COALESCE(
           (SELECT to_jsonb(p.id) FROM directory_people p WHERE p.id = COALESCE(m.new_id, s.value ->> 'person_id')),
           'null'::jsonb)))).*
FROM directory_downgrade_stash s
LEFT JOIN _w3b_map m ON m.old_id = s.value ->> 'person_id'
WHERE s.field = 'w3b_unmatched'
  AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source')
ON CONFLICT DO NOTHING;
INSERT INTO directory_source_events
SELECT (jsonb_populate_record(NULL::directory_source_events, s.value)).*
FROM directory_downgrade_stash s
WHERE s.field = 'w3b_event' AND EXISTS (SELECT 1 FROM org_sources o WHERE o.source = s.value ->> 'source')
ON CONFLICT DO NOTHING
"""

RESTORED_PEOPLE = """
SELECT DISTINCT COALESCE(m.new_id, s.value ->> 'person_id')
FROM directory_downgrade_stash s LEFT JOIN _w3b_map m ON m.old_id = s.value ->> 'person_id'
WHERE s.field = 'w3b_source_row'
"""

CLEAR_STASH = """
DELETE FROM directory_downgrade_stash
WHERE field IN ('w3b_source', 'w3b_source_row', 'w3b_unmatched', 'w3b_scim', 'w3b_event', 'w3b_identity', 'w3b_person')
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


def _run(script: str) -> None:
    for statement in script.split(";\n"):
        if statement.strip():
            op.execute(statement)


def _frozen_rederive():
    path = Path(__file__).with_name("0567_directory_source_rows.py")
    spec = importlib.util.spec_from_file_location("_frozen_0567_directory_source_rows", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    original = module._load_contributions

    def load_without_future(conn, person_ids):
        found = original(conn, person_ids)
        future = {
            (r[0], r[1])
            for r in conn.execute(
                sa.text(
                    "SELECT person_id, source FROM directory_source_rows "
                    "WHERE person_id = ANY(:ids) AND employment_status = 'future'"
                ),
                {"ids": list(found)},
            ).all()
        }
        for person_id, contribution in found.items():
            contribution["imports"] = [i for i in contribution["imports"] if (person_id, i["source"]) not in future]
        return found

    module._load_contributions = load_without_future
    return module._rederive


def _rederive_people(bind, person_ids) -> None:
    ids = sorted({p for p in person_ids if p})
    if not ids:
        return
    emails = [
        r[0]
        for r in bind.execute(
            sa.text("SELECT lower(primary_email) FROM directory_people WHERE id = ANY(:ids)"), {"ids": ids}
        ).all()
    ]
    _frozen_rederive()(bind, emails)


def upgrade() -> None:
    for statement in UPGRADE:
        op.execute(statement)
    bind = op.get_bind()
    exists = bind.execute(sa.text("SELECT to_regclass('directory_downgrade_stash')")).scalar()
    if exists is None:
        return
    _run(MAP_PEOPLE)
    op.execute(RESTORE_PEOPLE)
    op.execute(RESTORE_SOURCES)
    _run(RESTORE_ROWS)
    restored = [r[0] for r in bind.execute(sa.text(RESTORED_PEOPLE)).all()]
    _rederive_people(bind, restored)
    op.execute(CLEAR_STASH)
    op.execute("DROP TABLE IF EXISTS _w3b_map")
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext('directory_merge'))"))
    op.execute(ENSURE_STASH)
    _run(STASH_HR)
    _run(REMOVE_HR_SOURCES)
    affected = [r[0] for r in bind.execute(sa.text("SELECT person_id FROM _w3b_affected")).all()]
    _rederive_people(bind, affected)
    op.execute(FIND_ORPHANS)
    _run(STASH_ORPHANS)
    op.execute(DROP_ORPHANS)
    _run(DROP_TEMP)
    for statement in DOWNGRADE:
        op.execute(statement)
    op.execute(DROP_STASH_IF_EMPTY)
