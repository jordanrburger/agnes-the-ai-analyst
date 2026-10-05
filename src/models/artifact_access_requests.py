from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

ACCESS_REQUEST_STATUSES: tuple[str, ...] = ("pending", "approved", "declined", "resolved", "cancelled")


class ArtifactAccessRequest(Base):
    __tablename__ = "artifact_access_requests"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','approved','declined','resolved','cancelled')",
            name="ck_artifact_access_requests_status",
        ),
        Index(
            "uq_artifact_access_requests_pending",
            "artifact_id",
            "requester_user_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("idx_artifact_access_requests_artifact_status", "artifact_id", "status"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    requester_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    granted_level: Mapped[str | None] = mapped_column(String, nullable=True)
