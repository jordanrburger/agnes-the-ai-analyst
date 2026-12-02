"""ontology_drafts.auto: when the automatic proposal last ran, which documents it has seen, and the suggested types waiting for an admin

Revision ID: 0724_ontology_draft_auto
Revises: 0723_artifact_query_timing
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0724_ontology_draft_auto"
down_revision: str | Sequence[str] | None = "0723_artifact_query_timing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "ontology_drafts", sa.Column("auto", JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False)
    )


def downgrade() -> None:
    op.drop_column("ontology_drafts", "auto")
