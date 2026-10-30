"""agents.run_review: which of an agent's runs a reviewer checks before the answer is delivered

Revision ID: 0445_agents_run_review
Revises: 0444_issue_triage_version
Create Date: 2026-10-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0445_agents_run_review"
down_revision: str | Sequence[str] | None = "0444_issue_triage_version"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agents", sa.Column("run_review", sa.String(), server_default=sa.text("'off'"), nullable=False))
    op.create_check_constraint("ck_agents_run_review", "agents", "run_review IN ('off', 'background', 'always')")


def downgrade() -> None:
    op.drop_constraint("ck_agents_run_review", "agents", type_="check")
    op.drop_column("agents", "run_review")
