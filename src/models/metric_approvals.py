from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MetricOwner(Base):
    __tablename__ = "metric_owners"

    metric_id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_metric_owners_owner_user_id", "owner_user_id"),)


class MetricExecutionPolicy(Base):
    __tablename__ = "metric_execution_policies"

    metric_id: Mapped[str] = mapped_column(String, primary_key=True)
    refresh_on_open: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    filterable_dimensions: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    reader_time_range: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class MetricApproval(Base):
    __tablename__ = "metric_approvals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    metric_id: Mapped[str] = mapped_column(String, nullable=False)
    definition_hash: Mapped[str] = mapped_column(String, nullable=False)
    definition: Mapped[dict] = mapped_column(JSONB, nullable=False)
    contract: Mapped[dict] = mapped_column(JSONB, nullable=False)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    approved_by: Mapped[str] = mapped_column(String, nullable=False)
    approved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    admin_override: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    max_age_s: Mapped[int] = mapped_column(Integer, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference_certification_id: Mapped[str | None] = mapped_column(String, nullable=True)
    reference_request_hash: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("max_age_s >= 60", name="ck_metric_approvals_max_age_s"),
        Index("ix_metric_approvals_metric_id_approved_at", "metric_id", "approved_at"),
    )


class MetricReferenceLink(Base):
    __tablename__ = "metric_reference_links"

    metric_id: Mapped[str] = mapped_column(String, primary_key=True)
    certified_query_id: Mapped[str] = mapped_column(String, nullable=False)
    reference_request: Mapped[dict] = mapped_column(JSONB, nullable=False)
    reference_request_hash: Mapped[str] = mapped_column(String, nullable=False)
    certification_id: Mapped[str] = mapped_column(String, nullable=False)
    last_comparison: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    last_compared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    set_by: Mapped[str] = mapped_column(String, nullable=False)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_metric_reference_links_certified_query_id", "certified_query_id"),)
