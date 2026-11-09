"""session_facets.correct_refusal: the assistant rightly withheld what was asked

Revision ID: 0510_session_facets_correct_refusal
Revises: 0509_chat_turn_outputs
Create Date: 2026-11-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0510_session_facets_correct_refusal"
down_revision: str | Sequence[str] | None = "0509_chat_turn_outputs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("session_facets", sa.Column("correct_refusal", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("session_facets", "correct_refusal")
