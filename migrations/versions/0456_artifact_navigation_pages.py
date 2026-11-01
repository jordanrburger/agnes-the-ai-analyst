from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0456_artifact_navigation_pages"
down_revision = "0455_issue_participants"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "artifact_collections",
        sa.Column("navigation_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.drop_constraint("ck_artifact_collections_index_layout", "artifact_collections", type_="check")
    op.create_check_constraint(
        "ck_artifact_collections_index_layout", "artifact_collections", "index_layout IN ('cards', 'compact', 'list')"
    )
    op.add_column(
        "artifact_page_versions",
        sa.Column("source_type", sa.String(), nullable=False, server_default=sa.text("'markdown'")),
    )


def downgrade() -> None:
    op.execute("UPDATE artifact_collections SET index_layout = 'cards' WHERE index_layout = 'compact'")
    op.drop_constraint("ck_artifact_collections_index_layout", "artifact_collections", type_="check")
    op.create_check_constraint(
        "ck_artifact_collections_index_layout", "artifact_collections", "index_layout IN ('cards', 'list')"
    )
    op.drop_column("artifact_collections", "navigation_enabled")
    op.drop_column("artifact_page_versions", "source_type")
