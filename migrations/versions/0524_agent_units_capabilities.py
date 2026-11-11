from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0524_agent_units_capabilities"
down_revision: str | None = "0523_people_section"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE agent_units (
            id varchar PRIMARY KEY,
            lead_agent_id varchar NOT NULL UNIQUE REFERENCES agents (id) ON DELETE CASCADE,
            name varchar(80) NOT NULL,
            created_by_user_id varchar REFERENCES users (id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_agent_units_name CHECK (char_length(btrim(name)) BETWEEN 1 AND 80)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE capabilities (
            id varchar PRIMARY KEY,
            holder_kind varchar NOT NULL,
            holder_id varchar NOT NULL,
            name varchar(80) NOT NULL,
            description varchar(500),
            topic_id varchar REFERENCES session_taxonomy_nodes (id) ON DELETE SET NULL,
            state varchar NOT NULL DEFAULT 'declared',
            confirmed_by_holder_at timestamptz,
            last_evidence_at timestamptz,
            proposal_evidence_count integer NOT NULL DEFAULT 0,
            created_by_user_id varchar REFERENCES users (id) ON DELETE SET NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_capabilities_holder_kind CHECK (holder_kind IN ('person', 'agent')),
            CONSTRAINT ck_capabilities_state
                CHECK (state IN ('proposed', 'declared', 'confirmed', 'stale', 'retired', 'dismissed'))
        )
        """
    )
    op.execute("CREATE INDEX ix_capabilities_holder ON capabilities (holder_kind, holder_id, state)")
    op.execute("CREATE INDEX ix_capabilities_topic ON capabilities (topic_id)")
    op.execute(
        "CREATE UNIQUE INDEX ux_capabilities_active_name ON capabilities (holder_kind, holder_id, lower(name)) "
        "WHERE state IN ('proposed', 'declared', 'confirmed', 'stale')"
    )
    op.execute(
        """
        CREATE TABLE capability_evidence (
            id varchar PRIMARY KEY,
            evidence_key varchar NOT NULL UNIQUE,
            capability_id varchar REFERENCES capabilities (id) ON DELETE SET NULL,
            holder_kind varchar NOT NULL,
            holder_id varchar NOT NULL,
            kind varchar NOT NULL,
            ref varchar(200) NOT NULL,
            receiver_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            receiver_confirmed_at timestamptz,
            receiver_declined_at timestamptz,
            topic_id varchar REFERENCES session_taxonomy_nodes (id) ON DELETE SET NULL,
            occurred_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ck_capability_evidence_kind CHECK (kind IN ('help_recorded', 'artifact_shared',
                'question_answered', 'delegation_served', 'agent_task_delivered', 'memory_taught',
                'certification_resolved', 'channel_answer')),
            CONSTRAINT ck_capability_evidence_answer
                CHECK ((receiver_confirmed_at IS NULL) <> (receiver_declined_at IS NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_capability_evidence_holder ON capability_evidence "
        "(holder_kind, holder_id, receiver_confirmed_at)"
    )
    op.execute("CREATE INDEX ix_capability_evidence_capability ON capability_evidence (capability_id)")
    op.execute("CREATE INDEX ix_capability_evidence_receiver ON capability_evidence (receiver_user_id, created_at)")
    op.execute(
        "ALTER TABLE help_records ADD COLUMN capability_id varchar REFERENCES capabilities (id) ON DELETE SET NULL"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE help_records DROP COLUMN IF EXISTS capability_id")
    op.execute("DROP TABLE IF EXISTS capability_evidence")
    op.execute("DROP TABLE IF EXISTS capabilities")
    op.execute("DROP TABLE IF EXISTS agent_units")
