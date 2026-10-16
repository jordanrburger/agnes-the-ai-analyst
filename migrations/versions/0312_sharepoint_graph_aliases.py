"""sharepoint graph aliases: alias provenance by document

Revision ID: 0312_sharepoint_graph_aliases
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0312_sharepoint_graph_aliases"
down_revision: str | Sequence[str] | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_alias_file_sources",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("natural_key", sa.String(), nullable=False),
        sa.Column("corpus_file_id", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(
            ["type", "natural_key"],
            ["node_aliases.type", "node_aliases.natural_key"],
            ondelete="CASCADE",
            name="fk_node_alias_file_sources_alias",
        ),
        sa.ForeignKeyConstraint(
            ["corpus_file_id"],
            ["corpus_files.id"],
            ondelete="CASCADE",
            name="fk_node_alias_file_sources_file",
        ),
        sa.PrimaryKeyConstraint("type", "natural_key", "corpus_file_id"),
    )
    op.create_index("idx_node_alias_file_sources_file", "node_alias_file_sources", ["corpus_file_id"])


def downgrade() -> None:
    op.drop_index("idx_node_alias_file_sources_file", table_name="node_alias_file_sources")
    op.drop_table("node_alias_file_sources")
