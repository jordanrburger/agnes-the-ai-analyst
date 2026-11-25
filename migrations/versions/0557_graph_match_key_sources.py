"""graph_match_key_sources: a resolution key lasts only while a document naming it exists; merge scope; keep-apart by cluster side

Revision ID: 0557_graph_match_key_sources
Revises: 0556_graph_match_keys
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "0557_graph_match_key_sources"
down_revision: str | Sequence[str] | None = "0556_graph_match_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PURGE_FUNCTION = """
CREATE FUNCTION node_match_key_sources_purge() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    touched TEXT[];
BEGIN
    DELETE FROM node_match_keys k
    USING (SELECT DISTINCT type, natural_key FROM nmks_old) gone
    WHERE k.type = gone.type AND k.natural_key = gone.natural_key
      AND NOT EXISTS (
        SELECT 1 FROM node_match_key_sources s WHERE s.type = gone.type AND s.natural_key = gone.natural_key
      );
    WITH dropped AS (
        DELETE FROM graph_keep_apart g
        USING (SELECT DISTINCT type, natural_key FROM nmks_old) gone
        WHERE g.type = gone.type AND g.natural_key = gone.natural_key
          AND NOT EXISTS (
            SELECT 1 FROM node_match_key_sources s WHERE s.type = gone.type AND s.natural_key = gone.natural_key
          )
          AND NOT EXISTS (
            SELECT 1 FROM node_aliases a WHERE a.type = gone.type AND a.natural_key = gone.natural_key
          )
        RETURNING g.apart_id
    )
    SELECT array_agg(DISTINCT apart_id) INTO touched FROM dropped;
    IF touched IS NOT NULL THEN
        DELETE FROM graph_keep_apart g
        WHERE g.apart_id = ANY(touched)
          AND NOT EXISTS (SELECT 1 FROM graph_keep_apart o WHERE o.apart_id = g.apart_id AND o.side <> g.side);
    END IF;
    RETURN NULL;
END
$$
"""


def upgrade() -> None:
    op.add_column("node_match_keys", sa.Column("collections", ARRAY(sa.String()), nullable=True))

    op.create_table(
        "node_match_key_sources",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("natural_key", sa.String(), nullable=False),
        sa.Column("corpus_file_id", sa.String(), nullable=False),
        sa.ForeignKeyConstraint(["corpus_file_id"], ["corpus_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("type", "natural_key", "corpus_file_id", name="pk_node_match_key_sources"),
    )
    op.create_index("idx_node_match_key_sources_file", "node_match_key_sources", ["corpus_file_id"])

    op.rename_table("graph_keep_apart", "graph_keep_apart_pairs")
    op.execute("ALTER TABLE graph_keep_apart_pairs RENAME CONSTRAINT pk_graph_keep_apart TO pk_graph_keep_apart_pairs")
    op.execute("ALTER INDEX idx_graph_keep_apart_b RENAME TO idx_graph_keep_apart_pairs_b")
    op.create_table(
        "graph_keep_apart",
        sa.Column("apart_id", sa.String(), nullable=False),
        sa.Column("side", sa.SmallInteger(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("natural_key", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("merge_log_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("apart_id", "side", "natural_key", name="pk_graph_keep_apart"),
        sa.CheckConstraint("side IN (0, 1)", name="ck_graph_keep_apart_side"),
    )
    op.create_index("idx_graph_keep_apart_natural_key", "graph_keep_apart", ["type", "natural_key"])
    op.create_index("idx_graph_keep_apart_merge_log", "graph_keep_apart", ["merge_log_id"])
    op.execute(
        "INSERT INTO graph_keep_apart (apart_id, side, type, natural_key, created_by, merge_log_id, created_at) "
        "SELECT 'ka_' || md5(p.type || chr(31) || p.natural_key_a || chr(31) || p.natural_key_b), s.side, p.type, "
        "CASE WHEN s.side = 0 THEN p.natural_key_a ELSE p.natural_key_b END, p.created_by, p.merge_log_id, p.created_at "
        "FROM graph_keep_apart_pairs p CROSS JOIN (VALUES (0), (1)) AS s(side)"
    )
    op.drop_table("graph_keep_apart_pairs")

    op.execute(_PURGE_FUNCTION)
    op.execute(
        "CREATE TRIGGER trg_node_match_key_sources_purge AFTER DELETE ON node_match_key_sources "
        "REFERENCING OLD TABLE AS nmks_old FOR EACH STATEMENT EXECUTE FUNCTION node_match_key_sources_purge()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_node_match_key_sources_purge ON node_match_key_sources")
    op.execute("DROP FUNCTION IF EXISTS node_match_key_sources_purge()")

    op.create_table(
        "graph_keep_apart_pairs",
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("natural_key_a", sa.String(), nullable=False),
        sa.Column("natural_key_b", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("merge_log_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("type", "natural_key_a", "natural_key_b", name="pk_graph_keep_apart_pairs"),
        sa.CheckConstraint("natural_key_a < natural_key_b", name="ck_graph_keep_apart_ordered"),
    )
    op.execute(
        "INSERT INTO graph_keep_apart_pairs (type, natural_key_a, natural_key_b, created_by, merge_log_id, created_at) "
        "SELECT DISTINCT x.type, LEAST(x.natural_key, y.natural_key), GREATEST(x.natural_key, y.natural_key), "
        "x.created_by, x.merge_log_id, x.created_at FROM graph_keep_apart x "
        "JOIN graph_keep_apart y ON y.apart_id = x.apart_id AND x.side = 0 AND y.side = 1 "
        "WHERE x.natural_key <> y.natural_key ON CONFLICT DO NOTHING"
    )
    op.drop_index("idx_graph_keep_apart_merge_log", table_name="graph_keep_apart")
    op.drop_index("idx_graph_keep_apart_natural_key", table_name="graph_keep_apart")
    op.drop_table("graph_keep_apart")
    op.rename_table("graph_keep_apart_pairs", "graph_keep_apart")
    op.execute("ALTER TABLE graph_keep_apart RENAME CONSTRAINT pk_graph_keep_apart_pairs TO pk_graph_keep_apart")
    op.create_index("idx_graph_keep_apart_b", "graph_keep_apart", ["type", "natural_key_b"])

    op.drop_index("idx_node_match_key_sources_file", table_name="node_match_key_sources")
    op.drop_table("node_match_key_sources")
    op.drop_column("node_match_keys", "collections")
