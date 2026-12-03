"""brain_score_stories: a Brain Score set's story, the chats and Brain steps a run plays before its questions

Revision ID: 0730_brain_score_stories
Revises: 0729_brain_test_held
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0730_brain_score_stories"
down_revision: str | Sequence[str] | None = "0729_brain_test_held"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "brain_score_stories",
        sa.Column("set_id", sa.String(), sa.ForeignKey("brain_score_sets.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_table(
        "brain_score_story_steps",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "set_id",
            sa.String(),
            sa.ForeignKey("brain_score_stories.set_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("persona_id", sa.String(), sa.ForeignKey("brain_score_personas.id"), nullable=True),
        sa.Column("messages", JSONB(), nullable=True),
        sa.Column("stretch_to", sa.String(), nullable=True),
        sa.Column("checks", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.UniqueConstraint("set_id", "position", name="uq_brain_score_story_steps_position"),
        sa.CheckConstraint("kind IN ('chat', 'brain')", name="ck_brain_score_story_steps_kind"),
        sa.CheckConstraint(
            "(kind = 'chat') = (persona_id IS NOT NULL AND messages IS NOT NULL)",
            name="ck_brain_score_story_steps_chat",
        ),
        sa.CheckConstraint("(kind = 'brain') = (stretch_to IS NOT NULL)", name="ck_brain_score_story_steps_brain"),
    )


def downgrade() -> None:
    op.drop_table("brain_score_story_steps")
    op.drop_table("brain_score_stories")
