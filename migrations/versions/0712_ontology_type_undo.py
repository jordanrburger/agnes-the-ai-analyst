from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0712_ontology_type_undo"
down_revision = "0711_ontology_draft_questions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_drafts",
        sa.Column("type_undo", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("ontology_drafts", "type_undo")
