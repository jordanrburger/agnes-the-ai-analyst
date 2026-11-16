from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0568_artifact_edit_receipt_details"
down_revision: str | None = "0567_artifact_text_edits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifact_text_edits",
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column("artifact_text_edits", sa.Column("key_sha256", sa.Text(), nullable=True))
    op.create_index(
        "uq_artifact_text_edits_key",
        "artifact_text_edits",
        ["artifact_id", "key_sha256"],
        unique=True,
        postgresql_where=sa.text("key_sha256 IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_artifact_text_edits_key", table_name="artifact_text_edits")
    op.drop_column("artifact_text_edits", "key_sha256")
    op.drop_column("artifact_text_edits", "details")
