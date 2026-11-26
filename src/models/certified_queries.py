from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class CertifiedQuery(Base):
    __tablename__ = "certified_queries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    slug: Mapped[str] = mapped_column(String, nullable=False)
    title: Mapped[str] = mapped_column(String, nullable=False)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    sql: Mapped[str] = mapped_column(Text, nullable=False)
    parameters: Mapped[list] = mapped_column(JSONB, nullable=False)
    inputs: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    metric_id: Mapped[str | None] = mapped_column(String, nullable=True)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    definition_hash: Mapped[str] = mapped_column(String, nullable=False)
    canon_version: Mapped[int] = mapped_column(Integer, nullable=False)
    refresh_on_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    owner_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("uq_certified_queries_slug_live", "slug", unique=True, postgresql_where=text("deleted_at IS NULL")),
        Index("ix_certified_queries_owner_user_id", "owner_user_id"),
    )


class CertifiedQueryCertification(Base):
    __tablename__ = "certified_query_certifications"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    certified_query_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_queries.id", ondelete="CASCADE"), nullable=False
    )
    definition_hash: Mapped[str] = mapped_column(String, nullable=False)
    reference_owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    reference_params: Mapped[dict] = mapped_column(JSONB, nullable=False)
    expected_result: Mapped[dict] = mapped_column(JSONB, nullable=False)
    tolerance: Mapped[dict] = mapped_column(JSONB, nullable=False)
    input_fingerprints: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    certified_by: Mapped[str] = mapped_column(String, nullable=False)
    certified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    admin_override: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    part_hashes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_certified_query_certifications_query_certified_at", "certified_query_id", "certified_at"),
    )


class CertifiedQueryCheck(Base):
    __tablename__ = "certified_query_checks"

    certification_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_query_certifications.id", ondelete="CASCADE"), primary_key=True
    )
    last_check_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        CheckConstraint("status IN ('ok', 'mismatch', 'error')", name="ck_certified_query_checks_status"),
    )


class CertifiedQueryRecertificationNotice(Base):
    __tablename__ = "certified_query_recertification_notices"

    certification_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_query_certifications.id", ondelete="CASCADE"), primary_key=True
    )
    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ArtifactCertifiedLock(Base):
    __tablename__ = "artifact_certified_locks"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    query_name: Mapped[str] = mapped_column(String, primary_key=True)
    certified_query_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_queries.id", ondelete="CASCADE"), nullable=False
    )
    certification_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_query_certifications.id", ondelete="CASCADE"), nullable=False
    )
    definition_hash: Mapped[str] = mapped_column(String, nullable=False)
    sql: Mapped[str] = mapped_column(Text, nullable=False)
    parameters: Mapped[list] = mapped_column(JSONB, nullable=False)
    inputs: Mapped[list] = mapped_column(JSONB, nullable=False)
    locked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    locked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_artifact_certified_locks_certified_query_id", "certified_query_id"),)


class ArtifactCertifiedQueryUsage(Base):
    __tablename__ = "artifact_certified_query_usage"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    query_name: Mapped[str] = mapped_column(String, primary_key=True)
    certified_query_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_queries.id", ondelete="CASCADE"), nullable=False
    )
    certification_id: Mapped[str] = mapped_column(
        String, ForeignKey("certified_query_certifications.id", ondelete="CASCADE"), nullable=False
    )

    __table_args__ = (Index("ix_artifact_certified_query_usage_certified_query_id", "certified_query_id"),)
