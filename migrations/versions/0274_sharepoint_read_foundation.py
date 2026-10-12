"""sharepoint read foundation: corpus_files.sp_origin and the sp_content_dependencies store

Revision ID: 0274_sharepoint_read_foundation
Revises: 0272_memory_open_questions
Create Date: 2026-10-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0274_sharepoint_read_foundation"
down_revision: str | Sequence[str] | None = "0272_memory_open_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "corpus_files",
        sa.Column("sp_origin", sa.String(), nullable=False, server_default=sa.text("'non_sharepoint'")),
    )
    op.execute(
        "ALTER TABLE corpus_files ADD CONSTRAINT ck_corpus_files_sp_origin "
        "CHECK (sp_origin IN ('non_sharepoint', 'sharepoint')) NOT VALID"
    )
    op.execute("ALTER TABLE corpus_files VALIDATE CONSTRAINT ck_corpus_files_sp_origin")

    op.create_table(
        "sp_content_dependencies",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), primary_key=True),
        sa.Column("subject_kind", sa.String(), nullable=False),
        sa.Column("subject_id", sa.Text(), nullable=False),
        sa.Column("record_kind", sa.String(), nullable=False),
        sa.Column("corpus_file_id", sa.String(), nullable=True),
        sa.Column("sha256", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "subject_kind IN ('digest_version', 'memory_revision', 'agent_memory', 'chat_turn')",
            name="ck_sp_content_dependencies_subject_kind",
        ),
        sa.CheckConstraint(
            "record_kind IN ('legacy', 'none', 'file')",
            name="ck_sp_content_dependencies_record_kind",
        ),
    )
    op.create_index(
        "uq_sp_content_dependencies_subject",
        "sp_content_dependencies",
        ["subject_kind", "subject_id"],
        unique=True,
        postgresql_where=sa.text("corpus_file_id IS NULL"),
    )
    op.create_index(
        "uq_sp_content_dependencies_subject_file",
        "sp_content_dependencies",
        ["subject_kind", "subject_id", "corpus_file_id"],
        unique=True,
        postgresql_where=sa.text("corpus_file_id IS NOT NULL"),
    )
    op.execute(
        "INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind) "
        "SELECT 'digest_version', id || '@' || source_fingerprint, 'legacy' "
        "FROM knowledge_digests WHERE source_fingerprint IS NOT NULL"
    )
    op.execute(
        "INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind) "
        "SELECT 'memory_revision', item_id || ':' || revision, 'legacy' FROM memory_item_revisions"
    )
    op.execute(
        "INSERT INTO sp_content_dependencies (subject_kind, subject_id, record_kind) "
        "SELECT 'agent_memory', id, 'legacy' FROM agent_memories"
    )


def downgrade() -> None:
    op.drop_index("uq_sp_content_dependencies_subject_file", table_name="sp_content_dependencies")
    op.drop_index("uq_sp_content_dependencies_subject", table_name="sp_content_dependencies")
    op.drop_table("sp_content_dependencies")
    op.execute("ALTER TABLE corpus_files DROP CONSTRAINT ck_corpus_files_sp_origin")
    op.drop_column("corpus_files", "sp_origin")
