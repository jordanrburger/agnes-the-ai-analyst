from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class IssueConnector(Base):
    __tablename__ = "issue_connectors"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String, nullable=False)
    service_account_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    opens_threads: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    match_email_domains: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    filing_cap_per_min: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("20"))
    comment_cap_per_min: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("120"))
    filing_paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    filing_paused_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    cursor_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    last_feed_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_feed_position: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("filing_cap_per_min > 0 AND comment_cap_per_min > 0", name="ck_issue_connectors_caps"),
        Index("uq_issue_connectors_name", text("lower(name)"), unique=True),
        UniqueConstraint("service_account_id", name="uq_issue_connectors_service_account"),
    )
