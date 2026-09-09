"""data_app_tables — declarations for app-owned tables (hosted data apps).

Hosted data apps (``src/data_apps/``) are stateless by design: the sandbox
container is recreated on idle, ships a read-only-path-allowlisted token, and
``/api/query`` refuses anything but ``SELECT``. Variant A of the
"app-owned tables" design (see
``docs/superpowers/specs/2026-07-21-data-apps-design.md`` §9 and the
follow-on write-back plan) lets an app DECLARE a table's schema and APPEND
rows through a new write API; Agnes stores the rows as parquet parts under
the existing ``extract.duckdb`` contract and registers a normal
``table_registry`` row (``source_type="data_app"``, ``server_only=true``) so
the result is a catalog table like any other, queryable via ``agnes query``,
chat, and MCP.

This table is the declaration side of that contract — one row per
``(app_id, table_name)`` naming the parquet-backed view an app owns, its
current (additive-only) column list, and running stats a caller can read
without re-globbing the parquet directory on every request
(``row_count``/``size_bytes``/``part_count`` are maintained by
:meth:`DataAppTablesPgRepository.record_append` and refreshed exactly by
:meth:`DataAppTablesPgRepository.set_stats` after compaction). ``columns``
and ``primary_key`` are JSONB rather than normalized rows: the whole
declaration is read and rewritten as one unit on every schema evolution
(additive column changes), never queried column-by-column, so a second
table would only add an indirection with no query this repository ever
needs.

``view_name`` — the master/inner DuckDB view name a table resolves to
(``app_<slug>_<table>``, see the design's naming section) — is UNIQUE on its
own in addition to the ``(app_id, table_name)`` pair: two different apps
declaring a table that would collide on the SAME view name is exactly the
orphaned-view hazard a slug reused after app deletion creates, and this
constraint is what turns that into a clean ``409`` at declare time instead
of one app's rows silently unioning into another's.

``declared_via`` records whether a row came from the REST API or from a
deploy-time ``agnes-config/tables.json`` apply (see the design's "Deploy-time
``tables.json``" section) — informational only, no behavior branches on it
today, but knowing whether a table's shape is hand-authored or code-owned is
exactly the kind of provenance an admin auditing an app's data footprint asks
for first.

PG-first ratchet (A3): brand-new app-state table, Alembic-only — there is no
matching DuckDB ``_vN_to_v(N+1)`` step in ``src/db.py`` and ``SCHEMA_VERSION``
does not move. See ``CLAUDE.md`` -> "Dual-backend discipline" and
``docs/migrations.md`` -> "Adding a PG-only feature (post-A3)".

Revision ID: 0116_data_app_tables
Revises: 0115_chat_messages_llm_timing
Create Date: 2026-09-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0116_data_app_tables"
down_revision: str | None = "0115_chat_messages_llm_timing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_app_tables",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("app_slug", sa.String(), nullable=False),
        sa.Column("table_name", sa.String(), nullable=False),
        sa.Column("view_name", sa.String(), nullable=False, unique=True),
        sa.Column("source_name", sa.String(), nullable=False),
        sa.Column("columns", JSONB(), nullable=False),
        sa.Column("primary_key", JSONB(), nullable=True),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("row_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("part_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_append_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_compacted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("declared_via", sa.String(), nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("app_id", "table_name", name="uq_data_app_tables_app_id_table_name"),
    )
    op.create_index("idx_data_app_tables_app_id", "data_app_tables", ["app_id"])


def downgrade() -> None:
    op.drop_index("idx_data_app_tables_app_id", table_name="data_app_tables")
    op.drop_table("data_app_tables")
