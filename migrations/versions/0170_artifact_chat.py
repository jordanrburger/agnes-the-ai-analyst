"""artifacts — per-artifact "Ask Agnes" chat settings (spec §5.2).

Two new columns on ``artifacts`` hold the storage for the companion chat an
artifact's reader will be able to open from the reader menu:
``chat_enabled`` (off by default — an Editor turns it on per artifact once
the instance switch ``artifacts.chat.enabled`` is on) and ``chat_agent_id``
(an optional agent whose instructions the companion adopts; FK-less like
``expiry_reminder_agent_id`` because agents are soft-deleted, so the agent
delete cascade in ``app/api/agents_admin.py`` is what clears a pin rather
than a constraint).

This revision is storage only: the settings are written through
``ArtifactsService.update_settings`` in-process and reach no API response,
PATCH body, MCP argument, CLI flag or page yet — those ship with the
companion profile and the reader-side surfaces.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0170_artifact_chat
Revises: 0169_usage_telemetry_state
Create Date: 2026-09-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0170_artifact_chat"
down_revision: str | None = "0169_usage_telemetry_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if "chat_enabled" not in existing:
        op.add_column(
            "artifacts",
            sa.Column("chat_enabled", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        )
    if "chat_agent_id" not in existing:
        op.add_column("artifacts", sa.Column("chat_agent_id", sa.String(), nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "artifacts" not in set(insp.get_table_names()):
        return
    existing = {c["name"] for c in insp.get_columns("artifacts")}
    if "chat_agent_id" in existing:
        op.drop_column("artifacts", "chat_agent_id")
    if "chat_enabled" in existing:
        op.drop_column("artifacts", "chat_enabled")
