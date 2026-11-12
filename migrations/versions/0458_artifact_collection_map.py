from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0458_artifact_collection_map"
down_revision = "0457_artifact_navigation_pages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "artifact_collections",
        sa.Column("map_initially_open", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("artifact_collections", "map_initially_open")
