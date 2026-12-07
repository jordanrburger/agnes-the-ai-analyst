"""brain_score_story_recordings: the model answers a story got when it was recorded, replayed by later runs

Revision ID: 261207_bs_story_recordings
Revises: 261206_sc_redecide_purge_idx
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "261207_bs_story_recordings"
down_revision: str | Sequence[str] | None = "261206_sc_redecide_purge_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "brain_score_story_recordings",
        sa.Column(
            "set_id",
            sa.String(),
            sa.ForeignKey("brain_score_stories.set_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), sa.ForeignKey("brain_score_runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("code_version", sa.String(), nullable=False),
        sa.Column("calls", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("clocks", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )


def downgrade() -> None:
    op.drop_table("brain_score_story_recordings")
