"""audit_log: personal-capture rows keep the note, never the conversation, signal or turns

Revision ID: 0439_audit_capture_opaque
Revises: 0438_memory_item_links
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0439_audit_capture_opaque"
down_revision: str | Sequence[str] | None = "0438_memory_item_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if "audit_log" not in set(sa.inspect(bind).get_table_names()):
        return
    bind.execute(
        sa.text(
            "UPDATE audit_log SET params = params - 'signal_id' - 'turn_ids' "
            "WHERE action = 'memory.personal_capture' AND (params ? 'signal_id' OR params ? 'turn_ids')"
        )
    )
    bind.execute(
        sa.text(
            "UPDATE audit_log SET params = params - 'session_id' "
            "WHERE action = 'standing_instruction.capture' AND params ? 'session_id'"
        )
    )


def downgrade() -> None:
    pass
