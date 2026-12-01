from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0710_ontology_draft_questions"
down_revision = "0709_search_fp_no_endpoint"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_drafts",
        sa.Column("questions", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("ontology_drafts", "questions")
