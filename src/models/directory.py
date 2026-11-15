from __future__ import annotations

from datetime import datetime

from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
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
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    columns: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    stale_after_hours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mass_removal_threshold: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sync_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_sweep_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(String, nullable=True)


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
        CheckConstraint(
            "account_status IN ('active','suspended','disabled','deleted')",
            name="ck_directory_sync_rows_account_status",
        ),
        Index("ix_directory_sync_rows_email", "email"),
        Index("ix_directory_sync_rows_source_stale", "source", "stale_since"),
        Index("ix_directory_sync_rows_person_id", "person_id"),
        Index("ix_directory_sync_rows_external_id", "external_id"),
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
    person_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="SET NULL"), nullable=True
    )
    manager_external_id: Mapped[str | None] = mapped_column(String, nullable=True)
    aliases: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"))
    account_status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    photo_etag: Mapped[str | None] = mapped_column(String, nullable=True)


class DirectoryPhoto(Base):
    __tablename__ = "directory_photos"
    __table_args__ = (CheckConstraint("provider IN ('entra','google')", name="ck_directory_photos_provider"),)

    person_id: Mapped[str] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="CASCADE"), primary_key=True
    )
    provider: Mapped[str] = mapped_column(String, primary_key=True)
    etag: Mapped[str | None] = mapped_column(String, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    content: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DirectoryUnmatched(Base):
    __tablename__ = "directory_unmatched"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_directory_unmatched_source_external"),
        Index("ix_directory_unmatched_person_id", "person_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(String, ForeignKey("org_sources.source", ondelete="CASCADE"), nullable=False)
    external_id: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    reason: Mapped[str] = mapped_column(String, nullable=False)
    candidates: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    person_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="SET NULL"), nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


class DirectoryPerson(Base):
    __tablename__ = "directory_people"
    __table_args__ = (
        CheckConstraint("status IN ('active','departed')", name="ck_directory_people_status"),
        Index("uq_directory_people_lower_email", text("lower(primary_email)"), unique=True),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    primary_email: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    departed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DirectoryIdentity(Base):
    __tablename__ = "directory_identities"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('email','alias','entra','okta','google','employee_id','external')",
            name="ck_directory_identities_kind",
        ),
        Index("uq_directory_identities_kind_value", "kind", text("lower(value)"), unique=True),
        Index("ix_directory_identities_person_id", "person_id"),
    )

    person_id: Mapped[str] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DirectorySourceRow(Base):
    __tablename__ = "directory_source_rows"
    __table_args__ = (Index("ix_directory_source_rows_person_id", "person_id"),)

    source: Mapped[str] = mapped_column(String, ForeignKey("org_sources.source", ondelete="CASCADE"), primary_key=True)
    person_id: Mapped[str] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="CASCADE"), primary_key=True
    )
    email: Mapped[str] = mapped_column(String, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    present_fields: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class DirectoryAdminEdit(Base):
    __tablename__ = "directory_admin_edits"
    __table_args__ = (
        CheckConstraint(
            "field IN ('unit','manager_email','title','name','hidden')", name="ck_directory_admin_edits_field"
        ),
    )

    person_id: Mapped[str] = mapped_column(
        String, ForeignKey("directory_people.id", ondelete="CASCADE"), primary_key=True
    )
    field: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=True)
    set_by: Mapped[str | None] = mapped_column(String, nullable=True)
    set_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    report_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("directory_corrections.id", ondelete="SET NULL"), nullable=True
    )


class DirectoryImport(Base):
    __tablename__ = "directory_imports"
    __table_args__ = (
        CheckConstraint("mode IN ('replace','upsert','delete')", name="ck_directory_imports_mode"),
        CheckConstraint(
            "status IN ('planned','applied','refused','expired','reverted')", name="ck_directory_imports_status"
        ),
        CheckConstraint("channel IN ('web','cli','mcp','job')", name="ck_directory_imports_channel"),
        Index("ix_directory_imports_source_created", "source", text("created_at DESC")),
        Index(
            "uq_directory_imports_source_key",
            "source",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    mode: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    base_version: Mapped[int] = mapped_column(Integer, nullable=False)
    content_sha256: Mapped[str] = mapped_column(String, nullable=False)
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    changes: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    guards: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    before_rows: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    incoming_rows: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    channel: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    applied_by: Mapped[str | None] = mapped_column(String, nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    reverts: Mapped[str | None] = mapped_column(
        String, ForeignKey("directory_imports.id", ondelete="SET NULL"), nullable=True
    )
