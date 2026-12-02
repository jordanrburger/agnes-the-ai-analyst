from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0573_evidence_kept_reason"
down_revision: str | None = "0572_client_identity_hints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("improvement_proposal_evidence", sa.Column("kept_reason", sa.Text(), nullable=True))
    op.add_column("improvement_proposal_evidence", sa.Column("kept_subject", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("improvement_proposal_evidence", "kept_subject")
    op.drop_column("improvement_proposal_evidence", "kept_reason")
