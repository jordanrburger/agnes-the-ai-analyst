"""Artifact watches: an agent channel can relay its answer to Google Chat.

Revision ID: 0625_watch_google_chat
Revises: 0624_unit_groups
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0625_watch_google_chat"
down_revision: str | None = "0624_unit_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "ck_artifact_watch_channels_deliver_to"


def upgrade() -> None:
    op.execute(f"ALTER TABLE artifact_watch_channels DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(
        f"ALTER TABLE artifact_watch_channels ADD CONSTRAINT {_CONSTRAINT} "
        "CHECK (deliver_to IN ('agnes', 'telegram', 'slack', 'google_chat'))"
    )


def downgrade() -> None:
    op.execute("UPDATE artifact_watch_channels SET deliver_to = 'agnes' WHERE deliver_to = 'google_chat'")
    op.execute(f"ALTER TABLE artifact_watch_channels DROP CONSTRAINT {_CONSTRAINT}")
    op.execute(
        f"ALTER TABLE artifact_watch_channels ADD CONSTRAINT {_CONSTRAINT} "
        "CHECK (deliver_to IN ('agnes', 'telegram', 'slack'))"
    )
