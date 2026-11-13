from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0550_artifact_guest_epoch_observed"
down_revision: str | Sequence[str] | None = "0549_artifact_guests"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE artifact_guest_epoch ADD COLUMN IF NOT EXISTS observed_on boolean NOT NULL DEFAULT false")


def downgrade() -> None:
    op.execute("ALTER TABLE artifact_guest_epoch DROP COLUMN IF EXISTS observed_on")
