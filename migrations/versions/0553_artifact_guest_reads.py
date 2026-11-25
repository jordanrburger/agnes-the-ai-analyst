from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0553_artifact_guest_reads"
down_revision: str | Sequence[str] | None = "0552_artifact_guest_observed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "ux_artifact_reads_window"


def upgrade() -> None:
    op.add_column(
        "artifact_reads",
        sa.Column(
            "guest_id",
            sa.String(),
            sa.ForeignKey("artifact_guests.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_check_constraint("ck_artifact_reads_one_reader", "artifact_reads", "user_id IS NULL OR guest_id IS NULL")
    op.execute(sa.text(f"DROP INDEX IF EXISTS {_INDEX}"))
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX {_INDEX} ON artifact_reads "
            "(artifact_id, COALESCE(user_id, ''), COALESCE(guest_id, ''), anonymous, window_bucket)"
        )
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM artifact_reads WHERE guest_id IS NOT NULL"))
    op.execute(sa.text(f"DROP INDEX IF EXISTS {_INDEX}"))
    op.drop_constraint("ck_artifact_reads_one_reader", "artifact_reads", type_="check")
    op.drop_column("artifact_reads", "guest_id")
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX {_INDEX} ON artifact_reads "
            "(artifact_id, COALESCE(user_id, ''), anonymous, window_bucket)"
        )
    )
