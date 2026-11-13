from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0554_artifact_guest_invites"
down_revision: str | Sequence[str] | None = "0553_artifact_guest_reads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_guest_invites",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invited_by", sa.String(), nullable=False),
        sa.Column("email_canonical", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_artifact_guest_invites_inviter", "artifact_guest_invites", ["invited_by", "created_at"])
    op.create_index("ix_artifact_guest_invites_artifact", "artifact_guest_invites", ["artifact_id", "created_at"])
    op.create_index(
        "ix_artifact_guest_invites_recipient",
        "artifact_guest_invites",
        ["artifact_id", "email_canonical", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_artifact_guest_invites_recipient", table_name="artifact_guest_invites")
    op.drop_index("ix_artifact_guest_invites_artifact", table_name="artifact_guest_invites")
    op.drop_index("ix_artifact_guest_invites_inviter", table_name="artifact_guest_invites")
    op.drop_table("artifact_guest_invites")
