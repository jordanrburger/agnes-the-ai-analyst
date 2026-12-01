"""chat_sessions.acting_user_id, brain_score_run_id, brain_score_attempt_id and initiator_user_id: the Brain Score attempt a session answers as a persona, all set or all unset

Revision ID: 0707_chat_scoring_binding
Revises: 0706_data_app_screenshots
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0707_chat_scoring_binding"
down_revision: str | Sequence[str] | None = "0706_data_app_screenshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "ck_chat_sessions_scoring_binding_complete"


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("chat_sessions", sa.Column("acting_user_id", sa.String(), nullable=True))
    op.add_column("chat_sessions", sa.Column("brain_score_run_id", sa.String(), nullable=True))
    op.add_column("chat_sessions", sa.Column("brain_score_attempt_id", sa.String(), nullable=True))
    op.add_column("chat_sessions", sa.Column("initiator_user_id", sa.String(), nullable=True))
    op.create_check_constraint(
        _CONSTRAINT,
        "chat_sessions",
        "(acting_user_id IS NULL) = (brain_score_run_id IS NULL) "
        "AND (acting_user_id IS NULL) = (brain_score_attempt_id IS NULL) "
        "AND (acting_user_id IS NULL) = (initiator_user_id IS NULL) "
        "AND (acting_user_id IS NULL OR (acting_user_id <> '' AND brain_score_run_id <> '' "
        "AND brain_score_attempt_id <> '' AND initiator_user_id <> ''))",
    )


def downgrade() -> None:
    op.drop_constraint(_CONSTRAINT, "chat_sessions", type_="check")
    op.drop_column("chat_sessions", "initiator_user_id")
    op.drop_column("chat_sessions", "brain_score_attempt_id")
    op.drop_column("chat_sessions", "brain_score_run_id")
    op.drop_column("chat_sessions", "acting_user_id")
