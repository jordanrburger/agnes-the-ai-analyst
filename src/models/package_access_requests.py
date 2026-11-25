from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class PackageAccessRequest(Base):
    __tablename__ = "package_access_requests"
    __table_args__ = (
        Index("idx_package_access_requests_reader", "requested_by", "package_id"),
        Index("idx_package_access_requests_receiver", "receiver_request_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    package_id: Mapped[str] = mapped_column(String, ForeignKey("data_packages.id", ondelete="CASCADE"), nullable=False)
    requested_by: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    tables: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    destination: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    receiver_request_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status_url: Mapped[str | None] = mapped_column(String, nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String, nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
