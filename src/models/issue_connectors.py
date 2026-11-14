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
    PrimaryKeyConstraint,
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
    last_filing_overrun_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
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


class IssueConnectorPerson(Base):
    __tablename__ = "issue_connector_people"

    connector_id: Mapped[str] = mapped_column(String, ForeignKey("issue_connectors.id", ondelete="CASCADE"))
    external_user_id: Mapped[str] = mapped_column(String(256))
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    matched_user_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        PrimaryKeyConstraint("connector_id", "external_user_id", name="pk_issue_connector_people"),
        Index("idx_issue_connector_people_matched", "matched_user_id"),
    )


class IssueConnectorLink(Base):
    __tablename__ = "issue_connector_links"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    connector_id: Mapped[str] = mapped_column(
        String, ForeignKey("issue_connectors.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String, nullable=False)
    thread_ref: Mapped[str] = mapped_column(String(512), nullable=False)
    reporter_external_user_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_acked_event_id: Mapped[str | None] = mapped_column(String, nullable=True)
    last_acked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("role IN ('origin', 'mirror', 'responder')", name="ck_issue_connector_links_role"),
        UniqueConstraint("connector_id", "thread_ref", name="uq_issue_connector_links_thread"),
        UniqueConstraint("issue_id", "connector_id", name="uq_issue_connector_links_issue"),
        Index("uq_issue_connector_links_origin", "issue_id", unique=True, postgresql_where=text("role = 'origin'")),
        Index("idx_issue_connector_links_created", "connector_id", "created_at"),
    )


class IssueConnectorMessage(Base):
    __tablename__ = "issue_connector_messages"

    connector_id: Mapped[str] = mapped_column(String, ForeignKey("issue_connectors.id", ondelete="CASCADE"))
    external_message_id: Mapped[str] = mapped_column(String(512))
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    comment_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("issue_comments.id", ondelete="CASCADE"), nullable=True
    )
    event_id: Mapped[str | None] = mapped_column(String, nullable=True)
    direction: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("direction IN ('in', 'out')", name="ck_issue_connector_messages_direction"),
        PrimaryKeyConstraint("connector_id", "external_message_id", name="pk_issue_connector_messages"),
        Index("idx_issue_connector_messages_comment", "comment_id"),
        Index(
            "uq_issue_connector_messages_event",
            "connector_id",
            "event_id",
            unique=True,
            postgresql_where=text("event_id IS NOT NULL"),
        ),
        Index(
            "idx_issue_connector_messages_in", "connector_id", "created_at", postgresql_where=text("direction = 'in'")
        ),
    )
