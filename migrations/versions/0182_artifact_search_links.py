"""artifacts — full-text search index and links between artifacts.

``artifact_search_index`` holds, per artifact, the searchable text of its HEAD
version (title, summary, keywords and the document body) as a ``tsvector`` the
list search ranks against, plus the body itself for result snippets.
``version_number`` records which version the row was built from, so a head
change makes the row stale and the ``artifacts-index`` job rebuilds it. The
table is filled by that job, never by this migration: a body lives in object
storage, which a schema step must not read.

``artifact_links`` relates two artifacts. ``kind = 'reference'`` is detected
from the links inside the source's head version (``source_version`` says
which); ``kind = 'related'`` is added by hand (``created_by``).

Every FK cascades: purging an artifact drops its index row and its links.

PG-ONLY (A3 PG-first ratchet): Alembic is the only schema step, no
``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0182_artifact_search_links
Revises: 0179_agent_runs_attention_tool
Create Date: 2026-09-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import TSVECTOR

revision: str = "0182_artifact_search_links"
down_revision: str | None = "0179_agent_runs_attention_tool"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "artifact_search_index"
_LINKS = "artifact_links"


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if _INDEX not in existing:
        op.create_table(
            _INDEX,
            sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("version_number", sa.Integer(), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("tsv", TSVECTOR(), nullable=False),
            sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        )
        op.create_index("ix_artifact_search_index_tsv", _INDEX, ["tsv"], postgresql_using="gin")
    if _LINKS not in existing:
        op.create_table(
            _LINKS,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "source_artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column(
                "target_artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False
            ),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("source_version", sa.Integer(), nullable=True),
            sa.Column("created_by", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
            sa.CheckConstraint("kind IN ('reference', 'related')", name="ck_artifact_links_kind"),
            sa.CheckConstraint("source_artifact_id <> target_artifact_id", name="ck_artifact_links_not_self"),
            sa.UniqueConstraint("source_artifact_id", "target_artifact_id", "kind", name="uq_artifact_links_edge"),
        )
        op.create_index("ix_artifact_links_source", _LINKS, ["source_artifact_id"])
        op.create_index("ix_artifact_links_target", _LINKS, ["target_artifact_id"])


def downgrade() -> None:
    op.drop_table(_LINKS)
    op.drop_table(_INDEX)
