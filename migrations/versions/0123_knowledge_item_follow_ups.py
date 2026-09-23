"""knowledge_item_follow_ups — follow-up prompts a knowledge item offers.

Slice 2 of docs/superpowers/specs/2026-09-16-next-actions-memory-loop-
design.md. PG-ONLY (A3 ratchet): Alembic-only, no ``src/db.py`` step, no
DuckDB repository sibling. The GIN index serves the ``applies_to ?| refs``
overlap the serving query runs on every finished chat turn.

Revision ID: 0123_knowledge_item_follow_ups
Revises: 0122_session_facets
Create Date: 2026-09-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0123_knowledge_item_follow_ups"
down_revision: str | None = "0122_session_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "knowledge_item_follow_ups"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE in set(insp.get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("item_id", sa.String(), sa.ForeignKey("knowledge_items.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("applies_to", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'authored'")),
        sa.Column("evidence", postgresql.JSONB(), nullable=True),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.UniqueConstraint("item_id", "position", name="uq_knowledge_item_follow_ups_item_position"),
    )
    op.create_index("idx_knowledge_item_follow_ups_item", _TABLE, ["item_id"])
    op.create_index("ix_knowledge_item_follow_ups_applies_to", _TABLE, ["applies_to"], postgresql_using="gin")


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if _TABLE not in set(insp.get_table_names()):
        return
    existing = {ix["name"] for ix in insp.get_indexes(_TABLE)}
    for name in ("ix_knowledge_item_follow_ups_applies_to", "idx_knowledge_item_follow_ups_item"):
        if name in existing:
            op.drop_index(name, table_name=_TABLE)
    op.drop_table(_TABLE)
