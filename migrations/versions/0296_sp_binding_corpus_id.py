"""sharepoint binding corpus id: link each bound file's ACL set to its collection

Revision ID: 0296_sp_binding_corpus_id
Revises: 0288_drop_empty_analyst_facets
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0296_sp_binding_corpus_id"
down_revision: str | Sequence[str] | None = "0288_drop_empty_analyst_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FILE_CORPUS_FK = "fk_sp_file_bindings_file_corpus"


def upgrade() -> None:
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_corpus_files_id_corpus ON corpus_files (id, corpus_id)")
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_corpus_files_non_sharepoint ON corpus_files (corpus_id) "
        "WHERE sp_origin <> 'sharepoint'"
    )
    op.execute("ALTER TABLE sp_file_bindings ADD COLUMN IF NOT EXISTS corpus_id VARCHAR")
    op.execute(
        "UPDATE sp_file_bindings b SET corpus_id = f.corpus_id FROM corpus_files f "
        "WHERE f.id = b.corpus_file_id AND b.corpus_id IS DISTINCT FROM f.corpus_id"
    )
    op.execute("ALTER TABLE sp_file_bindings ALTER COLUMN corpus_id SET NOT NULL")
    exists = op.get_bind().execute(sa.text("SELECT 1 FROM pg_constraint WHERE conname = :n"), {"n": FILE_CORPUS_FK})
    if exists.first() is None:
        op.create_foreign_key(
            FILE_CORPUS_FK,
            "sp_file_bindings",
            "corpus_files",
            ["corpus_file_id", "corpus_id"],
            ["id", "corpus_id"],
            onupdate="CASCADE",
            ondelete="CASCADE",
        )
    op.execute(
        "CREATE INDEX IF NOT EXISTS ix_sp_file_bindings_corpus_set ON sp_file_bindings (corpus_id, acl_set_id) "
        "WHERE binding_state = 'verified'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_sp_file_bindings_corpus_set")
    op.execute(f"ALTER TABLE sp_file_bindings DROP CONSTRAINT IF EXISTS {FILE_CORPUS_FK}")
    op.execute("ALTER TABLE sp_file_bindings DROP COLUMN IF EXISTS corpus_id")
    op.execute("DROP INDEX IF EXISTS ix_corpus_files_non_sharepoint")
    op.execute("DROP INDEX IF EXISTS ix_corpus_files_id_corpus")
