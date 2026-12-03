"""brain_score_story_results: what each story step of a Brain Score run did and how its checks came out

Revision ID: 261203_brain_score_story_results
Revises: 0732_brain_test_real_rows
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "261203_brain_score_story_results"
down_revision: str | Sequence[str] | None = "0732_brain_test_real_rows"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "brain_score_story_results",
        sa.Column("run_id", sa.String(), sa.ForeignKey("brain_score_runs.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("position", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("outcome", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("checks", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "finished_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("brain_score_story_results")
