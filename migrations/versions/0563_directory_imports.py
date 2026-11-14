"""Import plans and their history: plan, apply, refuse and revert per source.

Revision ID: 0563_directory_imports
Revises: 0562_directory_source_rows
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0563_directory_imports"
down_revision: str | None = "0562_directory_source_rows"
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


def upgrade() -> None:
    for statement in CREATE_TABLE.split(";\n"):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS directory_imports")
