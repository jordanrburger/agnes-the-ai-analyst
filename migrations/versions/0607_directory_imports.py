"""Import plans and their history: plan, apply, refuse and revert per source.

Revision ID: 0607_directory_imports
Revises: 0606_directory_source_rows
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0607_directory_imports"
down_revision: str | None = "0606_directory_source_rows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


CREATE_TABLE = """
CREATE TABLE directory_imports (
    id varchar PRIMARY KEY,
    source varchar NOT NULL,
    mode varchar NOT NULL,
    status varchar NOT NULL,
    base_version integer NOT NULL,
    content_sha256 varchar NOT NULL,
    generated_at timestamptz,
    summary jsonb NOT NULL DEFAULT '{}'::jsonb,
    changes jsonb NOT NULL DEFAULT '[]'::jsonb,
    guards jsonb NOT NULL DEFAULT '[]'::jsonb,
    before_rows bytea,
    incoming_rows bytea,
    created_by varchar,
    channel varchar NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    applied_by varchar,
    applied_at timestamptz,
    idempotency_key varchar,
    reverts varchar REFERENCES directory_imports (id) ON DELETE SET NULL,
    CONSTRAINT ck_directory_imports_mode CHECK (mode IN ('replace','upsert','delete')),
    CONSTRAINT ck_directory_imports_status CHECK (status IN ('planned','applied','refused','expired','reverted')),
    CONSTRAINT ck_directory_imports_channel CHECK (channel IN ('web','cli','mcp','job'))
);
CREATE INDEX ix_directory_imports_source_created ON directory_imports (source, created_at DESC);
CREATE UNIQUE INDEX uq_directory_imports_source_key ON directory_imports (source, idempotency_key)
    WHERE idempotency_key IS NOT NULL
"""


STASH = """
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM directory_imports) THEN
        CREATE TABLE IF NOT EXISTS directory_downgrade_stash (
            field varchar NOT NULL, key varchar NOT NULL, value jsonb, PRIMARY KEY (field, key)
        );
        INSERT INTO directory_downgrade_stash (field, key, value)
        SELECT 'directory_import', i.id,
               jsonb_build_object(
                   'source', i.source, 'mode', i.mode, 'status', i.status, 'base_version', i.base_version,
                   'content_sha256', i.content_sha256, 'generated_at', i.generated_at, 'summary', i.summary,
                   'changes', i.changes, 'guards', i.guards,
                   'before_rows', encode(i.before_rows, 'base64'),
                   'incoming_rows', encode(i.incoming_rows, 'base64'),
                   'created_by', i.created_by, 'channel', i.channel, 'created_at', i.created_at,
                   'applied_by', i.applied_by, 'applied_at', i.applied_at,
                   'idempotency_key', i.idempotency_key, 'reverts', i.reverts)
        FROM directory_imports i
        ON CONFLICT DO NOTHING;
    END IF;
END $$
"""

RESTORE = """
DO $$
BEGIN
    IF to_regclass('directory_downgrade_stash') IS NOT NULL THEN
        INSERT INTO directory_imports
            (id, source, mode, status, base_version, content_sha256, generated_at, summary, changes, guards,
             before_rows, incoming_rows, created_by, channel, created_at, applied_by, applied_at, idempotency_key)
        SELECT s.key, s.value ->> 'source', s.value ->> 'mode', s.value ->> 'status',
               (s.value ->> 'base_version')::integer, s.value ->> 'content_sha256',
               (s.value ->> 'generated_at')::timestamptz, s.value -> 'summary', s.value -> 'changes',
               s.value -> 'guards', decode(s.value ->> 'before_rows', 'base64'),
               decode(s.value ->> 'incoming_rows', 'base64'), s.value ->> 'created_by', s.value ->> 'channel',
               (s.value ->> 'created_at')::timestamptz, s.value ->> 'applied_by',
               (s.value ->> 'applied_at')::timestamptz, s.value ->> 'idempotency_key'
        FROM directory_downgrade_stash s
        WHERE s.field = 'directory_import'
        ON CONFLICT DO NOTHING;
        UPDATE directory_imports i SET reverts = s.value ->> 'reverts'
        FROM directory_downgrade_stash s
        WHERE s.field = 'directory_import' AND s.key = i.id AND s.value ->> 'reverts' IS NOT NULL
          AND EXISTS (SELECT 1 FROM directory_imports r WHERE r.id = s.value ->> 'reverts');
        DELETE FROM directory_downgrade_stash WHERE field = 'directory_import';
        IF NOT EXISTS (SELECT 1 FROM directory_downgrade_stash) THEN
            DROP TABLE directory_downgrade_stash;
        END IF;
    END IF;
END $$
"""


def upgrade() -> None:
    for statement in CREATE_TABLE.split(";\n"):
        op.execute(statement)
    op.execute(RESTORE)


def downgrade() -> None:
    op.execute(STASH)
    op.execute("DROP TABLE IF EXISTS directory_imports")
