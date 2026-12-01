from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0710_document_reader_workbooks"
down_revision = "0709_document_reader_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_reader_access", sa.Column("evidence_verified_until", sa.DateTime(timezone=True)))
    op.create_table(
        "document_reader_workbooks",
        sa.Column("file_id", sa.String(), sa.ForeignKey("corpus_files.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("prepared_sha256", sa.String(), nullable=False),
        sa.Column("evidence_sha256", sa.String(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False),
        sa.CheckConstraint("octet_length(payload) BETWEEN 1 AND 1048576", name="ck_document_reader_workbook_size"),
    )


def downgrade() -> None:
    op.drop_table("document_reader_workbooks")
    op.drop_column("document_reader_access", "evidence_verified_until")
