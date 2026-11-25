from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0655_document_reader_access"
down_revision = "0654_issue_comment_automated"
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
    op.drop_table("document_reader_files")
    op.drop_table("document_reader_access")
    op.drop_table("document_source_collections")
