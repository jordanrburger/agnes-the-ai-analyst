from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0538_claims_document_status"
down_revision: str | Sequence[str] | None = "0537_workflow_job_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("claims", sa.Column("document_status", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("claims", "document_status")
