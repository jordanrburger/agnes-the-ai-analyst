"""Agent units, Capabilities and Capability evidence, and the Capability on a help record.

Revision ID: 0561_agent_units_capabilities
Revises: 0560_people_section

The downgrade stashes every agent unit, Capability, Capability evidence row and help-record Capability link into
``directory_downgrade_stash``, and the upgrade restores them with their ids. A row whose user, agent or holder was
deleted while the database was rolled back is skipped, and a link to a deleted topic or Capability is left empty.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0561_agent_units_capabilities"
down_revision: str | None = "0560_people_section"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM agent_units)
       OR EXISTS (SELECT 1 FROM capabilities)
       OR EXISTS (SELECT 1 FROM capability_evidence)
       OR EXISTS (SELECT 1 FROM help_records WHERE capability_id IS NOT NULL) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'agent_units', id, to_jsonb(u) FROM agent_units u
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'capabilities', id, to_jsonb(c) FROM capabilities c
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'capability_evidence', id, to_jsonb(e) FROM capability_evidence e
        ON CONFLICT DO NOTHING;
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'help_capability', id, to_jsonb(capability_id) FROM help_records WHERE capability_id IS NOT NULL
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO agent_units (id, lead_agent_id, name, created_by_user_id, created_at, updated_at)
        SELECT r.id, r.lead_agent_id, r.name,
               CASE WHEN EXISTS (SELECT 1 FROM users u WHERE u.id = r.created_by_user_id)
                    THEN r.created_by_user_id END,
               r.created_at, r.updated_at
        FROM directory_downgrade_stash s, jsonb_populate_record(NULL::agent_units, s.value) r
        WHERE s.field = 'agent_units' AND EXISTS (SELECT 1 FROM agents g WHERE g.id = r.lead_agent_id)
        ON CONFLICT DO NOTHING;
        INSERT INTO capabilities (id, holder_kind, holder_id, name, description, topic_id, state,
                                  confirmed_by_holder_at, last_evidence_at, proposal_evidence_count,
                                  created_by_user_id, created_at, updated_at)
        SELECT r.id, r.holder_kind, r.holder_id, r.name, r.description,
               CASE WHEN EXISTS (SELECT 1 FROM session_taxonomy_nodes t WHERE t.id = r.topic_id)
                    THEN r.topic_id END,
               r.state, r.confirmed_by_holder_at, r.last_evidence_at, r.proposal_evidence_count,
               CASE WHEN EXISTS (SELECT 1 FROM users u WHERE u.id = r.created_by_user_id)
                    THEN r.created_by_user_id END,
               r.created_at, r.updated_at
        FROM directory_downgrade_stash s, jsonb_populate_record(NULL::capabilities, s.value) r
        WHERE s.field = 'capabilities'
          AND ((r.holder_kind = 'person' AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.holder_id))
               OR (r.holder_kind = 'agent' AND EXISTS (SELECT 1 FROM agents g WHERE g.id = r.holder_id)))
        ON CONFLICT DO NOTHING;
        INSERT INTO capability_evidence (id, evidence_key, capability_id, holder_kind, holder_id, kind, ref,
                                         receiver_user_id, receiver_confirmed_at, receiver_declined_at,
                                         topic_id, occurred_at, created_at)
        SELECT r.id, r.evidence_key,
               CASE WHEN EXISTS (SELECT 1 FROM capabilities c WHERE c.id = r.capability_id)
                    THEN r.capability_id END,
               r.holder_kind, r.holder_id, r.kind, r.ref, r.receiver_user_id,
               r.receiver_confirmed_at, r.receiver_declined_at,
               CASE WHEN EXISTS (SELECT 1 FROM session_taxonomy_nodes t WHERE t.id = r.topic_id)
                    THEN r.topic_id END,
               r.occurred_at, r.created_at
        FROM directory_downgrade_stash s, jsonb_populate_record(NULL::capability_evidence, s.value) r
        WHERE s.field = 'capability_evidence'
          AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.receiver_user_id)
          AND ((r.holder_kind = 'person' AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.holder_id))
               OR (r.holder_kind = 'agent' AND EXISTS (SELECT 1 FROM agents g WHERE g.id = r.holder_id)))
        ON CONFLICT DO NOTHING;
        UPDATE help_records h SET capability_id = s.value #>> '{}'
        FROM directory_downgrade_stash s
        WHERE s.field = 'help_capability' AND s.key = h.id
          AND EXISTS (SELECT 1 FROM capabilities c WHERE c.id = s.value #>> '{}');
        DELETE FROM directory_downgrade_stash
        WHERE field IN ('agent_units', 'capabilities', 'capability_evidence', 'help_capability');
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
    op.execute(RESTORE_FROM_STASH)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute("ALTER TABLE help_records DROP COLUMN IF EXISTS capability_id")
    op.execute("DROP TABLE IF EXISTS capability_evidence")
    op.execute("DROP TABLE IF EXISTS capabilities")
    op.execute("DROP TABLE IF EXISTS agent_units")
