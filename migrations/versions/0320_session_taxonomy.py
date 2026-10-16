"""session analysis: durable taxonomy nodes, events and conversation paths

Revision ID: 0320_session_taxonomy
Revises: 0319_session_probe_and_fit_mode
Create Date: 2026-10-15
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0320_session_taxonomy"
down_revision: str | Sequence[str] | None = "0319_session_probe_and_fit_mode"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PATHS_VIEW = """
CREATE VIEW session_conversation_paths AS
SELECT
    f.source,
    f.thread_id,
    CASE
        WHEN f.is_probe THEN 'probe'
        WHEN topic.id IS NOT NULL THEN 'placed'
        ELSE 'unplaced'
    END AS placement,
    a.run_id,
    a.topic_id AS cluster_id,
    topic.id AS topic_id,
    topic.name AS topic_name,
    category.id AS category_id,
    category.name AS category_name,
    theme.id AS theme_id,
    theme.name AS theme_name
FROM session_facets f
LEFT JOIN (
    SELECT id FROM session_topic_runs
    WHERE status = 'active'
    ORDER BY completed_at DESC
    LIMIT 1
) r ON TRUE
LEFT JOIN session_topic_assignments a
    ON a.run_id = r.id AND a.source = f.source AND a.thread_id = f.thread_id AND NOT f.is_probe
LEFT JOIN session_topics t
    ON t.run_id = a.run_id AND t.topic_id = a.topic_id
LEFT JOIN session_taxonomy_nodes linked
    ON linked.id = t.node_id
LEFT JOIN session_taxonomy_nodes topic
    ON topic.id = CASE WHEN linked.status = 'merged' THEN linked.merged_into_id ELSE linked.id END
    AND topic.level = 'topic'
    AND topic.status IN ('active', 'dormant')
LEFT JOIN session_taxonomy_nodes category
    ON category.id = topic.parent_id AND category.level = 'category' AND category.status = 'active'
LEFT JOIN session_taxonomy_nodes theme
    ON theme.id = category.parent_id AND theme.level = 'theme' AND theme.status = 'active'
"""


def upgrade() -> None:
    op.create_table(
        "session_taxonomy_nodes",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("level", sa.String(), nullable=False),
        sa.Column("parent_id", sa.String(), nullable=True),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("name_pinned", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("merged_into_id", sa.String(), nullable=True),
        sa.Column("centroid", postgresql.ARRAY(sa.REAL()), nullable=True),
        sa.Column("named_centroid", postgresql.ARRAY(sa.REAL()), nullable=True),
        sa.Column("absent_cold_refits", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("named_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_run_id", sa.String(), nullable=True),
        sa.Column("last_run_id", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["parent_id"], ["session_taxonomy_nodes.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["merged_into_id"], ["session_taxonomy_nodes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_session_taxonomy_nodes_level_status", "session_taxonomy_nodes", ["level", "status"])
    op.create_index("ix_session_taxonomy_nodes_parent", "session_taxonomy_nodes", ["parent_id"])

    op.create_table(
        "session_taxonomy_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("node_id", sa.String(), nullable=False),
        sa.Column("related_node_id", sa.String(), nullable=True),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        sa.ForeignKeyConstraint(["node_id"], ["session_taxonomy_nodes.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["related_node_id"], ["session_taxonomy_nodes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_session_taxonomy_events_created_at", "session_taxonomy_events", ["created_at"])
    op.create_index("ix_session_taxonomy_events_node", "session_taxonomy_events", ["node_id"])

    op.add_column("session_topics", sa.Column("node_id", sa.String(), nullable=True))
    op.add_column("session_topics", sa.Column("match_kind", sa.String(), nullable=True))
    op.add_column("session_topics", sa.Column("match_cosine", sa.Float(), nullable=True))
    op.create_foreign_key(
        "session_topics_node_id_fkey",
        "session_topics",
        "session_taxonomy_nodes",
        ["node_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_session_topics_node", "session_topics", ["node_id"])

    op.execute(_PATHS_VIEW)


def downgrade() -> None:
    op.execute("DROP VIEW IF EXISTS session_conversation_paths")
    op.drop_index("ix_session_topics_node", table_name="session_topics")
    op.drop_constraint("session_topics_node_id_fkey", "session_topics", type_="foreignkey")
    op.drop_column("session_topics", "match_cosine")
    op.drop_column("session_topics", "match_kind")
    op.drop_column("session_topics", "node_id")
    op.drop_index("ix_session_taxonomy_events_node", table_name="session_taxonomy_events")
    op.drop_index("ix_session_taxonomy_events_created_at", table_name="session_taxonomy_events")
    op.drop_table("session_taxonomy_events")
    op.drop_index("ix_session_taxonomy_nodes_parent", table_name="session_taxonomy_nodes")
    op.drop_index("ix_session_taxonomy_nodes_level_status", table_name="session_taxonomy_nodes")
    op.drop_table("session_taxonomy_nodes")
