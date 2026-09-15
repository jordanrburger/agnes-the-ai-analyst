"""Design systems (Publications) — PG-ONLY (A3). Spec §12.

Same posture as ``src/models/publications.py``: brand-new app-state tables,
Alembic-only (``0122_publications``), no ``src/db.py`` ladder step, and a
Postgres-only repository (``src/repositories/design_systems_pg.py``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DesignSystem(Base):
    __tablename__ = "design_systems"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id"), nullable=False)
    forked_from: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    next_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    head_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_design_systems_owner", "owner_user_id"),)


class DesignSystemVersion(Base):
    __tablename__ = "design_system_versions"

    design_system_id: Mapped[str] = mapped_column(
        String, ForeignKey("design_systems.id", ondelete="CASCADE"), primary_key=True
    )
    number: Mapped[int] = mapped_column(Integer, primary_key=True)
    bundle_key: Mapped[str] = mapped_column(Text, nullable=False)
    bundle_sha256: Mapped[str] = mapped_column(String, nullable=False)
    bundle_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    author_user_id: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
