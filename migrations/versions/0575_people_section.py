"""The People section: job descriptions, help records, directory corrections and agent placement.

Revision ID: 0575_people_section
Revises: 0574_resolve_stale_review_holds

The downgrade stashes every row it drops (job descriptions, help records, directory corrections) and every
value it drops from the ``agents`` placement columns and from ``agent_contacts.is_backup`` into
``directory_downgrade_stash``, and the upgrade restores them with their ids. A row whose user or agent was deleted
while the database was rolled back is skipped.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0575_people_section"
down_revision: str | None = "0574_resolve_stale_review_holds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM job_descriptions)
       OR EXISTS (SELECT 1 FROM help_records)
       OR EXISTS (SELECT 1 FROM directory_corrections)
       OR EXISTS (SELECT 1 FROM agents WHERE unit_path IS NOT NULL OR parent_agent_id IS NOT NULL)
       OR EXISTS (SELECT 1 FROM agent_contacts WHERE is_backup) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'job_descriptions', user_id, to_jsonb(j) FROM job_descriptions j
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'help_records', id, to_jsonb(h) FROM help_records h
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'directory_corrections', id, to_jsonb(c) FROM directory_corrections c
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'agent_placement', id, jsonb_build_object('unit_path', unit_path, 'parent_agent_id', parent_agent_id)
        FROM agents WHERE unit_path IS NOT NULL OR parent_agent_id IS NOT NULL
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'agent_contact_backup', agent_id || ':' || user_id, 'true'::jsonb FROM agent_contacts
        WHERE is_backup
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO job_descriptions
        SELECT r.* FROM directory_downgrade_stash s, jsonb_populate_record(NULL::job_descriptions, s.value) r
        WHERE s.field = 'job_descriptions' AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.user_id)
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_corrections
        SELECT r.* FROM directory_downgrade_stash s, jsonb_populate_record(NULL::directory_corrections, s.value) r
        WHERE s.field = 'directory_corrections' AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.reporter_user_id)
        ON CONFLICT DO NOTHING;
        INSERT INTO help_records
        SELECT r.* FROM directory_downgrade_stash s, jsonb_populate_record(NULL::help_records, s.value) r
        WHERE s.field = 'help_records'
          AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.helper_user_id)
          AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.helped_user_id)
          AND EXISTS (SELECT 1 FROM agents g WHERE g.id = r.agent_id)
        ON CONFLICT DO NOTHING;
        UPDATE agents a
        SET unit_path = NULLIF(s.value -> 'unit_path', 'null'::jsonb),
            parent_agent_id = CASE
                WHEN EXISTS (SELECT 1 FROM agents p WHERE p.id = s.value ->> 'parent_agent_id')
                THEN s.value ->> 'parent_agent_id'
            END
        FROM directory_downgrade_stash s
        WHERE s.field = 'agent_placement' AND s.key = a.id;
        UPDATE agent_contacts c SET is_backup = true
        FROM directory_downgrade_stash s
        WHERE s.field = 'agent_contact_backup' AND s.key = c.agent_id || ':' || c.user_id;
        DELETE FROM directory_downgrade_stash
        WHERE field IN ('job_descriptions', 'help_records', 'directory_corrections', 'agent_placement',
                        'agent_contact_backup');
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
        """
        CREATE TABLE job_descriptions (
            user_id varchar PRIMARY KEY REFERENCES users (id) ON DELETE CASCADE,
            text text NOT NULL DEFAULT '',
            responsibilities jsonb NOT NULL DEFAULT '[]'::jsonb,
            help_counts_hidden boolean NOT NULL DEFAULT false,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        """
        CREATE TABLE help_records (
            id varchar PRIMARY KEY,
            helper_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            helped_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            agent_id varchar NOT NULL REFERENCES agents (id) ON DELETE CASCADE,
            session_id varchar,
            run_id varchar,
            what varchar(120) NOT NULL,
            ref varchar(500),
            state varchar NOT NULL DEFAULT 'recorded',
            recorded_at timestamptz NOT NULL DEFAULT now(),
            decided_at timestamptz,
            CONSTRAINT ck_help_records_state CHECK (state IN ('recorded', 'confirmed', 'declined', 'hidden'))
        )
        """
    )
    op.execute("CREATE INDEX ix_help_records_helped_recorded ON help_records (helped_user_id, recorded_at)")
    op.execute("CREATE INDEX ix_help_records_helper_state ON help_records (helper_user_id, state, recorded_at)")
    op.execute("CREATE INDEX ix_help_records_session ON help_records (session_id)")
    op.execute(
        """
        CREATE TABLE directory_corrections (
            id varchar PRIMARY KEY,
            reporter_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            about_email varchar NOT NULL,
            field varchar NOT NULL,
            proposed varchar(200) NOT NULL,
            note varchar(500),
            state varchar NOT NULL DEFAULT 'open',
            decided_by varchar,
            decided_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_directory_corrections_field CHECK (field IN ('manager', 'unit', 'title', 'other')),
            CONSTRAINT ck_directory_corrections_state CHECK (state IN ('open', 'applied', 'declined'))
        )
        """
    )
    op.execute("CREATE INDEX ix_directory_corrections_state_created ON directory_corrections (state, created_at)")
    op.execute(
        "CREATE INDEX ix_directory_corrections_reporter_created ON directory_corrections (reporter_user_id, created_at)"
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_directory_corrections_open ON directory_corrections "
        "(reporter_user_id, about_email, field, proposed) WHERE state = 'open'"
    )
    op.execute(
        "ALTER TABLE agents ADD COLUMN parent_agent_id varchar REFERENCES agents (id) ON DELETE SET NULL, "
        "ADD COLUMN unit_path jsonb"
    )
    op.execute("CREATE INDEX ix_agents_parent_agent_id ON agents (parent_agent_id)")
    op.execute("ALTER TABLE agent_contacts ADD COLUMN is_backup boolean NOT NULL DEFAULT false")
    op.execute(RESTORE_FROM_STASH)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute("ALTER TABLE agent_contacts DROP COLUMN IF EXISTS is_backup")
    op.execute("DROP INDEX IF EXISTS ix_agents_parent_agent_id")
    op.execute("ALTER TABLE agents DROP COLUMN IF EXISTS unit_path, DROP COLUMN IF EXISTS parent_agent_id")
    op.execute("DROP TABLE IF EXISTS directory_corrections")
    op.execute("DROP TABLE IF EXISTS help_records")
    op.execute("DROP TABLE IF EXISTS job_descriptions")
