"""llm_calls: calls made for a person's own memory keep no reference to the conversation

Revision ID: 0367_llm_calls_personal_opaque
Revises: 0366_agent_schedule_proposals
Create Date: 2026-10-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0367_llm_calls_personal_opaque"
down_revision: str | Sequence[str] | None = "0366_agent_schedule_proposals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERSONAL_PURPOSES = ("personal_signal_pass", "personal_capture_gate", "standing_instruction_capture")


def upgrade() -> None:
    bind = op.get_bind()
    if "llm_calls" not in set(sa.inspect(bind).get_table_names()):
        return
    bind.execute(
        sa.text(
            "UPDATE llm_calls SET "
            "subject_id = CASE WHEN subject_id IS NULL OR subject_id ~ '^personal:[0-9a-f]{32}$' THEN subject_id "
            "ELSE 'personal:' || md5(random()::text || id) END, "
            "session_id = NULL, turn_id = NULL "
            "WHERE purpose = ANY(:purposes)"
        ),
        {"purposes": list(PERSONAL_PURPOSES)},
    )


def downgrade() -> None:
    pass
