from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

OWNERSHIP_TRANSFER_STATUSES: tuple[str, ...] = ("pending", "accepted", "declined", "cancelled", "superseded")


class ArtifactOwnershipTransfer(Base):
    __tablename__ = "artifact_ownership_transfers"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','superseded')",
            name="ck_artifact_ownership_transfers_status",
        ),
        CheckConstraint(
            "char_length(message) <= 1000",
            name="ck_artifact_ownership_transfers_message_len",
        ),
        Index(
            "uq_artifact_ownership_transfers_pending",
            "artifact_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("idx_artifact_ownership_transfers_to", "to_user_id", "status", "created_at"),
        Index("idx_artifact_ownership_transfers_from", "from_user_id", "status", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    from_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    to_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''"))
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    close_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
