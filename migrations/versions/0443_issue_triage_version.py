"""issue_triage: a version per assignment, so a reassign made from a stale view is refused

Revision ID: 0443_issue_triage_version
Revises: 0442_issue_released_keys
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0443_issue_triage_version"
down_revision: str | Sequence[str] | None = "0442_issue_released_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_triage", sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False))
    op.create_index("idx_issue_triage_responder", "issue_triage", ["responder_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_issue_triage_responder", table_name="issue_triage")
    op.drop_column("issue_triage", "version")
