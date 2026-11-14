"""The piece of work each Capability evidence ask is about, so an open ask stays answerable.

Revision ID: 0565_capability_evidence_asks
Revises: 0564_users_lower_email_index

The downgrade stashes every open ask into ``directory_downgrade_stash``, and the upgrade restores them with their
ids. An ask whose receiver was deleted while the database was rolled back is skipped.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0565_capability_evidence_asks"
down_revision: str | None = "0564_users_lower_email_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


STASH_DOWNGRADE = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM capability_evidence_asks) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'capability_evidence_asks', id, to_jsonb(a) FROM capability_evidence_asks a
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""


RESTORE_FROM_STASH = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO capability_evidence_asks
        SELECT r.* FROM directory_downgrade_stash s, jsonb_populate_record(NULL::capability_evidence_asks, s.value) r
        WHERE s.field = 'capability_evidence_asks' AND EXISTS (SELECT 1 FROM users u WHERE u.id = r.receiver_user_id)
        ON CONFLICT DO NOTHING;
        DELETE FROM directory_downgrade_stash WHERE field = 'capability_evidence_asks';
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
        CREATE TABLE capability_evidence_asks (
            id varchar PRIMARY KEY,
            evidence_key varchar NOT NULL UNIQUE,
            receiver_user_id varchar NOT NULL REFERENCES users (id) ON DELETE CASCADE,
            holder_kind varchar NOT NULL,
            holder_id varchar NOT NULL,
            kind varchar NOT NULL,
            ref varchar(200) NOT NULL,
            occurred_at timestamptz NOT NULL,
            thread_id varchar,
            asked_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_capability_evidence_asks_receiver ON capability_evidence_asks (receiver_user_id, asked_at)"
    )
    op.execute(RESTORE_FROM_STASH)
    op.execute(DROP_STASH_IF_EMPTY)


def downgrade() -> None:
    op.execute(STASH_DOWNGRADE)
    op.execute("DROP TABLE IF EXISTS capability_evidence_asks")
