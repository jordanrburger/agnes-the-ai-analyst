"""issue_triage_rubric.coordinators_description: what the coordinators take on purpose

Revision ID: 261203_triage_coordinators_desc
Revises: 0732_brain_test_real_rows, 261203_bs_attempt_error_msg, 261203_instance_mirror
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_triage_coordinators_desc"
down_revision: str | Sequence[str] | None = (
    "0732_brain_test_real_rows",
    "261203_bs_attempt_error_msg",
    "261203_instance_mirror",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_triage_rubric", sa.Column("coordinators_description", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_triage_rubric", "coordinators_description")
