"""SQLAlchemy model behind ``data_app_tables`` — declarations for app-owned
tables (hosted data apps' write-back path).

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
this table landed after the DuckDB app-state backend was frozen, so there is
no ``src/db.py`` ladder step and no DuckDB repository sibling. See
``docs/migrations.md`` -> "Adding a PG-only feature (post-A3)".

See ``migrations/versions/0120_data_app_tables.py`` for the full design
rationale (why a hosted data app needs an owned, catalog-visible table at
all, why ``columns``/``primary_key`` are JSONB rather than normalized rows,
and why ``view_name`` carries its own UNIQUE constraint alongside
``(app_id, table_name)``). Nullability and defaults here MUST mirror that
migration exactly — ``tests/db_pg/test_alembic_roundtrip.py::
test_no_model_migration_drift`` diffs this model against the live schema on
every run.
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataAppTable(Base):
    __tablename__ = "data_app_tables"
    __table_args__ = (
        sa.UniqueConstraint("app_id", "table_name", name="uq_data_app_tables_app_id_table_name"),
        sa.Index("idx_data_app_tables_app_id", "app_id"),
    )

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    app_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    app_slug: Mapped[str] = mapped_column(sa.String, nullable=False)
    table_name: Mapped[str] = mapped_column(sa.String, nullable=False)
    view_name: Mapped[str] = mapped_column(sa.String, nullable=False, unique=True)
    source_name: Mapped[str] = mapped_column(sa.String, nullable=False)
    columns: Mapped[list] = mapped_column(JSONB, nullable=False)
    primary_key: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    description: Mapped[str] = mapped_column(sa.Text, nullable=False, server_default="")
    row_count: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, server_default="0")
    part_count: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    last_append_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    last_compacted_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    declared_via: Mapped[str] = mapped_column(sa.String, nullable=False)
    created_by: Mapped[str] = mapped_column(sa.String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
