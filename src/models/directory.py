from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class OrgSource(Base):
    __tablename__ = "org_sources"
    __table_args__ = (CheckConstraint("kind IN ('import','admin','sync')", name="ck_org_sources_kind"),)

    source: Mapped[str] = mapped_column(String, primary_key=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    imported_by: Mapped[str | None] = mapped_column(String, nullable=True)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    matched_count: Mapped[int] = mapped_column(Integer, nullable=False)
    unmatched_count: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'import'"))
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    missing_scope: Mapped[str | None] = mapped_column(String, nullable=True)
    renamed_from: Mapped[str | None] = mapped_column(String, nullable=True)


class UserOrgAttributes(Base):
    __tablename__ = "user_org_attributes"

    email: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(
        String, ForeignKey("org_sources.source", ondelete="CASCADE"), nullable=False, index=True
    )
    unit: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    unit_path: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    manager_email: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    filled_from: Mapped[dict[str, str] | None] = mapped_column(JSONB, nullable=True)


class DirectorySyncRow(Base):
    __tablename__ = "directory_sync_rows"
    __table_args__ = (
        Index("ix_directory_sync_rows_email", "email"),
        Index("ix_directory_sync_rows_source_stale", "source", "stale_since"),
    )

    source: Mapped[str] = mapped_column(String, ForeignKey("org_sources.source", ondelete="CASCADE"), primary_key=True)
    email: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    unit: Mapped[str | None] = mapped_column(String, nullable=True)
    unit_path: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    manager_email: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    stale_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
