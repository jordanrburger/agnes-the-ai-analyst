from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0558_people_section"
down_revision: str | None = "0557_graph_match_key_sources"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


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


def downgrade() -> None:
    op.execute("ALTER TABLE agent_contacts DROP COLUMN IF EXISTS is_backup")
    op.execute("DROP INDEX IF EXISTS ix_agents_parent_agent_id")
    op.execute("ALTER TABLE agents DROP COLUMN IF EXISTS unit_path, DROP COLUMN IF EXISTS parent_agent_id")
    op.execute("DROP TABLE IF EXISTS directory_corrections")
    op.execute("DROP TABLE IF EXISTS help_records")
    op.execute("DROP TABLE IF EXISTS job_descriptions")
