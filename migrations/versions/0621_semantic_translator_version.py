from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0621_semantic_translator_version"
down_revision = "0620_remove_maintainer_ops"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "semantic_models",
        sa.Column("translator_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("semantic_models", "translator_version")
