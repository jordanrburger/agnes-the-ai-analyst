"""graph_match_keys: durable entity-resolution keys and keep-apart pairs for the Knowledge Graph

Revision ID: 0549_graph_match_keys
Revises: 0548_artifact_comment_asset_refs
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0549_graph_match_keys"
down_revision: str | Sequence[str] | None = "0548_artifact_comment_asset_refs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_match_keys",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("key_kind", sa.String(), nullable=False),
        sa.Column("key_value", sa.String(), nullable=False),
        sa.Column("natural_key", sa.String(), nullable=False),
        sa.Column("rule", sa.String(), nullable=False),
        sa.Column("automatic", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("type", "key_kind", "key_value", "natural_key", name="pk_node_match_keys"),
    )
    op.create_index("idx_node_match_keys_natural_key", "node_match_keys", ["type", "natural_key"])

    op.create_table(
        "graph_keep_apart",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("natural_key_a", sa.String(), nullable=False),
        sa.Column("natural_key_b", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("merge_log_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("type", "natural_key_a", "natural_key_b", name="pk_graph_keep_apart"),
        sa.CheckConstraint("natural_key_a < natural_key_b", name="ck_graph_keep_apart_ordered"),
    )
    op.create_index("idx_graph_keep_apart_b", "graph_keep_apart", ["type", "natural_key_b"])


def downgrade() -> None:
    op.drop_index("idx_graph_keep_apart_b", table_name="graph_keep_apart")
    op.drop_table("graph_keep_apart")
    op.drop_index("idx_node_match_keys_natural_key", table_name="node_match_keys")
    op.drop_table("node_match_keys")
