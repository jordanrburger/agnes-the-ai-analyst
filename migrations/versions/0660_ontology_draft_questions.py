from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0660_ontology_draft_questions"
down_revision = "0659_sharepoint_reader_binding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_drafts",
        sa.Column("questions", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("ontology_drafts", "questions")
