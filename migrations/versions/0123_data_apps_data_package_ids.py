"""data_apps.data_package_ids — which data package(s) a hosted app is built on.

A JSONB list of ``data_packages.id`` values, purely declarative metadata
(issue #2554): it does not narrow the app's own service token, and nothing
enforces that the app's code only reads the declared packages. It exists so
an agent (or a human) can learn what an app is built on without opening its
source and guessing from the SQL.

For a **hosted** app the deploy hook (``src.data_apps.tables_service
.apply_tables_file``) sources it from a ``data_packages`` key alongside the
existing ``tables`` key in ``agnes-config/tables.json`` — same file, same
hook, same precedent as app-owned table declarations. For a **linked** app
(no repo in Agnes) it is set directly via ``PATCH /api/data-apps/{slug}``.

Every serializer returns the IDs ONLY, never expanded into package names,
descriptions or table lists — ``GET /api/data-packages/*`` is
``require_admin``-gated and ``GET /api/data-apps/{slug}`` is not, so
expanding here would let a non-admin viewer learn about (or probe the
existence of) packages they have no grant on.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline").
``data_apps``/``data_apps_pg`` is an existing pre-A3 pair; a schema change to
its Postgres side alone follows ``docs/migrations.md``'s "Adding a PG-only
feature" recipe — same precedent as ``data_identity`` (revision ``0113``).
There is deliberately no matching ``_vN_to_v(N+1)`` step in ``src/db.py``: a
DuckDB-backed row lacks the column, every reader goes through
``src.data_apps.packages.declared_package_ids_of`` (absent -> ``[]``), and the
one write path (``DataAppsRepository.set_data_package_ids``) raises
``RequiresPostgresBackend`` -> 501 there.

``NOT NULL`` with a ``server_default`` of ``'[]'::jsonb`` so existing rows
read as an empty list and ``tests/db_pg/test_schema_parity.py``'s
PG-only-required-column check stays satisfied (it tolerates a PG-only NOT
NULL column iff it carries a default).

Revision ID: 0123_data_apps_data_package_ids
Revises: 0122_session_facets
Create Date: 2026-09-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0123_data_apps_data_package_ids"
down_revision: str | None = "0122_session_facets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "data_apps" not in set(insp.get_table_names()):
        return
    existing_cols = {col["name"] for col in insp.get_columns("data_apps")}
    if "data_package_ids" in existing_cols:
        return
    op.add_column(
        "data_apps",
        sa.Column("data_package_ids", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "data_apps" not in set(insp.get_table_names()):
        return
    existing_cols = {col["name"] for col in insp.get_columns("data_apps")}
    if "data_package_ids" in existing_cols:
        op.drop_column("data_apps", "data_package_ids")
