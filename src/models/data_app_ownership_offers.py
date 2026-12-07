from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

DATA_APP_OFFER_STATUSES: tuple[str, ...] = ("pending", "accepted", "declined", "cancelled", "closed")


class DataAppOwnershipOffer(Base):
    __tablename__ = "data_app_ownership_offers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','closed')",
            name="ck_data_app_ownership_offers_status",
        ),
        CheckConstraint(
            "char_length(message) <= 1000",
            name="ck_data_app_ownership_offers_message_len",
        ),
        Index(
            "uq_data_app_ownership_offers_pending",
            "app_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("idx_data_app_ownership_offers_to", "to_user_id", "status", "created_at"),
        Index("idx_data_app_ownership_offers_from", "from_user_id", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    from_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    to_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    owner_data_access_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    keep_as_collaborator: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    close_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
