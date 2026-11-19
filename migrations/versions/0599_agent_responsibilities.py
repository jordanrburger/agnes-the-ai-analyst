"""What an agent answers for: ordered Responsibilities with who proposed and who approved each.

The downgrade copies every row of `agent_responsibilities` into `directory_downgrade_stash` before it drops
the table. The upgrade recreates the table and writes the rows back with the same `(agent_id, position)`,
skipping a row whose agent was deleted while the database was rolled back and clearing a reviewer who was.

Revision ID: 0599_agent_responsibilities
Revises: 0598_correction_manager_confirm
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0599_agent_responsibilities"
down_revision: str | None = "0598_correction_manager_confirm"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


ENSURE_STASH = """
CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
    field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
)
"""

STASH_DOWNGRADE = """
INSERT INTO directory_downgrade_stash (field, key, value)
SELECT 'agent_responsibility', r.agent_id || '|' || r.position::text, to_jsonb(r)
FROM agent_responsibilities r
ON CONFLICT (field, key) DO UPDATE SET value = EXCLUDED.value
"""

RESTORE_FROM_STASH = """
INSERT INTO agent_responsibilities (agent_id, position, text, proposed_by, approved_by, approved_at)
SELECT r.agent_id, r.position, r.text, r.proposed_by,
       CASE WHEN EXISTS (SELECT 1 FROM users u WHERE u.id = r.approved_by) THEN r.approved_by END,
       r.approved_at
FROM directory_downgrade_stash s, LATERAL jsonb_populate_record(NULL::agent_responsibilities, s.value) r
WHERE s.field = 'agent_responsibility' AND EXISTS (SELECT 1 FROM agents a WHERE a.id = r.agent_id)
"""

CLEAR_STASH = "DELETE FROM directory_downgrade_stash WHERE field = 'agent_responsibility'"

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
        CREATE TABLE agent_responsibilities (
            agent_id varchar NOT NULL REFERENCES agents (id) ON DELETE CASCADE,
            position integer NOT NULL,
            text varchar(300) NOT NULL,
            proposed_by varchar,
            approved_by varchar REFERENCES users (id) ON DELETE SET NULL,
            approved_at timestamptz,
            PRIMARY KEY (agent_id, position),
            CONSTRAINT ck_agent_responsibilities_text CHECK (char_length(btrim(text)) BETWEEN 1 AND 300)
        )
        """
    )
    bind = op.get_bind()
    if bind.exec_driver_sql("SELECT to_regclass('directory_downgrade_stash')").scalar() is not None:
        op.execute(RESTORE_FROM_STASH)
        op.execute(CLEAR_STASH)
        op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(ENSURE_STASH)
    op.execute(STASH_DOWNGRADE)
    op.execute("DROP TABLE IF EXISTS agent_responsibilities")
    op.execute(DROP_STASH_IF_EMPTY)
