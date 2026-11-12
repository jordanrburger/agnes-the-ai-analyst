from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0536_claims_document_status"
down_revision: str | Sequence[str] | None = "0535_artifact_recent_opens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("claims", sa.Column("document_status", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("claims", "document_status")
