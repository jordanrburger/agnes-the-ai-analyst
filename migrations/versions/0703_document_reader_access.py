from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0703_document_reader_access"
down_revision = "0702_chunks_missing_embed_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "document_source_collections",
        sa.Column(
            "collection_id",
            sa.String(),
            sa.ForeignKey("file_corpora.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("connection_id", sa.String(), nullable=False, unique=True),
        sa.UniqueConstraint("collection_id", "connection_id"),
    )
    op.create_table(
        "document_reader_access",
        sa.Column("connection_id", sa.String(), sa.ForeignKey("source_connections.id", ondelete="CASCADE")),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE")),
        sa.Column("collection_id", sa.String(), sa.ForeignKey("file_corpora.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("refresh_id", sa.Uuid()),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True)),
        sa.Column("verified_until", sa.DateTime(timezone=True)),
        sa.Column("connection_config", sa.Text()),
        sa.Column("credential_name", sa.String()),
        sa.Column("credential_updated_at", sa.DateTime(timezone=True)),
        sa.Column("verified_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("cursor", sa.String()),
        sa.PrimaryKeyConstraint("connection_id", "user_id"),
        sa.ForeignKeyConstraint(
            ["collection_id", "connection_id"],
            ["document_source_collections.collection_id", "document_source_collections.connection_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_document_reader_access_collection", "document_reader_access", ["collection_id"])
    op.create_table(
        "document_reader_files",
        sa.Column("connection_id", sa.String()),
        sa.Column("user_id", sa.String()),
        sa.Column("file_id", sa.String(), sa.ForeignKey("corpus_files.id", ondelete="CASCADE")),
        sa.Column("file_sha256", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("connection_id", "user_id", "file_id"),
        sa.ForeignKeyConstraint(
            ["connection_id", "user_id"],
            ["document_reader_access.connection_id", "document_reader_access.user_id"],
            ondelete="CASCADE",
        ),
    )
    op.create_index("ix_document_reader_files_file", "document_reader_files", ["file_id"])


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("LOCK TABLE document_source_collections IN ACCESS EXCLUSIVE MODE"))
    drained = conn.execute(
        sa.text(
            "SELECT COALESCE(bool_and(pg_try_advisory_xact_lock("
            "hashtextextended('document-reader-collection:' || collection_id, 0))), true) "
            "FROM document_source_collections"
        )
    ).scalar_one()
    if not drained:
        raise RuntimeError("Wait for managed document refreshes to stop before downgrading.")
    protected = conn.execute(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM document_source_collections dsc WHERE "
            "EXISTS (SELECT 1 FROM corpus_files f WHERE f.corpus_id = dsc.collection_id) OR "
            "EXISTS (SELECT 1 FROM corpus_chunks c WHERE c.corpus_id = dsc.collection_id) OR "
            "EXISTS (SELECT 1 FROM corpus_file_sources s WHERE s.corpus_id = dsc.collection_id))"
        )
    ).scalar_one()
    if protected:
        raise RuntimeError("Retire managed document Collections and purge their indexed content before downgrading.")
    op.drop_table("document_reader_files")
    op.drop_table("document_reader_access")
    op.drop_table("document_source_collections")
