from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0702_sharepoint_reader_binding"
down_revision = "0701_document_reader_workbooks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("document_reader_access", sa.Column("authority", JSONB(), nullable=True))


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(sa.text("LOCK TABLE document_reader_access IN ACCESS EXCLUSIVE MODE"))
    enrolled = conn.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM document_reader_access WHERE authority IS NOT NULL)")
    ).scalar_one()
    if enrolled:
        raise RuntimeError("Remove delegated SharePoint reader enrollments before downgrading.")
    op.drop_column("document_reader_access", "authority")
