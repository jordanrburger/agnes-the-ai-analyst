"""personal agents: the About section a person writes for their Chief of Staff

Revision ID: 0452_personal_agent_about
Revises: 0451_standing_capture_telemetry
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0452_personal_agent_about"
down_revision: str | Sequence[str] | None = "0451_standing_capture_telemetry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE personal_agents ADD COLUMN IF NOT EXISTS about TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE personal_agents DROP COLUMN IF EXISTS about")
