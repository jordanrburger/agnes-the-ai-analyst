"""brain_score_attempts.error_message: what the chat said when an answer failed

Revision ID: 261203_bs_attempt_error_msg
Revises: 0732_agent_flag_details
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_bs_attempt_error_msg"
down_revision: str | Sequence[str] | None = "0732_agent_flag_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("brain_score_attempts", sa.Column("error_message", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("brain_score_attempts", "error_message")
