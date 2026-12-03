"""session classification history: the owner a rating was made for, and indexes for the keyset pages

Revision ID: 261203_sc_history_owner
Revises: 261203_artifact_brain, 261203_brain_score_story_results, 261203_triage_coordinators_desc
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_sc_history_owner"
down_revision: str | Sequence[str] | None = (
    "261203_artifact_brain",
    "261203_brain_score_story_results",
    "261203_triage_coordinators_desc",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_TABLE = "session_classification_history"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("user_id", sa.String(), nullable=True))
    op.create_index("ix_session_classification_history_rated", _TABLE, ["rated_at", "id"])
    op.create_index("ix_session_classification_history_user", _TABLE, ["user_id", "rated_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_session_classification_history_user", table_name=_TABLE)
    op.drop_index("ix_session_classification_history_rated", table_name=_TABLE)
    op.drop_column(_TABLE, "user_id")
