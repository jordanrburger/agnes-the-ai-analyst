from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

RESPONDER_KINDS: tuple[str, ...] = ("group", "support_tracker")
DEFAULT_RESPONDER_ID = "default"
RUBRIC_ROW_ID = "instance"
TRIAGE_JOB_KIND = "issue-triage"
TRIAGE_RETRY_IN_SECONDS = 60


class IssueTriage(Base):
    __tablename__ = "issue_triage"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[str] = mapped_column(String, nullable=False)
    responder_id: Mapped[str | None] = mapped_column(String, nullable=True)
    responder_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    set_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    set_by: Mapped[str | None] = mapped_column(String, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))

    __table_args__ = (
        CheckConstraint("state IN ('waiting', 'decided', 'skipped', 'failed')", name="ck_issue_triage_state"),
        CheckConstraint(
            "(state = 'waiting') = (responder_id IS NULL) AND (responder_id IS NULL) = (responder_kind IS NULL)",
            name="ck_issue_triage_responder",
        ),
        Index("idx_issue_triage_waiting", "set_at", postgresql_where=text("state = 'waiting'")),
        Index("idx_issue_triage_responder", "responder_id"),
    )


class IssueResponderMove(Base):
    __tablename__ = "issue_responder_moves"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    move: Mapped[str] = mapped_column(String, nullable=False)
    from_responder_id: Mapped[str | None] = mapped_column(String, nullable=True)
    to_responder_id: Mapped[str] = mapped_column(String, nullable=False)
    to_responder_kind: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String, nullable=True)
    related_issue_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("issue_reports.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("idx_issue_responder_moves_issue", "issue_id", "created_at"),)


class IssueAnswerHold(Base):
    __tablename__ = "issue_answer_holds"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    connector_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("issue_connectors.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False)
    answer_by: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    verdict: Mapped[str | None] = mapped_column(String, nullable=True)
    answer_comment_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("issue_comments.id", ondelete="SET NULL"), nullable=True
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolve_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(
            "state IN ('answering', 'solved', 'routed', 'resolved', 'closed')", name="ck_issue_answer_holds_state"
        ),
        CheckConstraint("verdict IS NULL OR verdict IN ('solved', 'escalate')", name="ck_issue_answer_holds_verdict"),
        Index("idx_issue_answer_holds_answering", "answer_by", postgresql_where=text("state = 'answering'")),
        Index("idx_issue_answer_holds_solved", "resolve_after", postgresql_where=text("state = 'solved'")),
    )


class IssueDuplicate(Base):
    __tablename__ = "issue_duplicates"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    original_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False)
    move_id: Mapped[str] = mapped_column(
        String, ForeignKey("issue_responder_moves.id", ondelete="CASCADE"), nullable=False
    )
    marked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("issue_id <> original_id", name="ck_issue_duplicates_not_self"),
        Index("idx_issue_duplicates_original", "original_id"),
    )


class IssueReleasedKey(Base):
    __tablename__ = "issue_released_keys"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    external_key: Mapped[str] = mapped_column(String, primary_key=True)
    cause: Mapped[str] = mapped_column(String, nullable=False)
    move_id: Mapped[str] = mapped_column(
        String, ForeignKey("issue_responder_moves.id", ondelete="CASCADE"), nullable=False
    )
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    withdraw_answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdraw_outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    withdraw_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    withdraw_next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    withdraw_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (CheckConstraint("cause IN ('decline', 'withdraw')", name="ck_issue_released_keys_cause"),)


class IssueRelink(Base):
    __tablename__ = "issue_relinks"

    issue_id: Mapped[str] = mapped_column(String, ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True)
    from_key: Mapped[str] = mapped_column(String, primary_key=True)
    cause: Mapped[str] = mapped_column(String, nullable=False)
    released_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fence_old_key: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    move_id: Mapped[str] = mapped_column(
        String, ForeignKey("issue_responder_moves.id", ondelete="CASCADE"), nullable=False
    )
    relinked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    answered_key: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (CheckConstraint("cause IN ('decline', 'withdraw')", name="ck_issue_relinks_cause"),)


class IssueTriageRubric(Base):
    __tablename__ = "issue_triage_rubric"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    responders: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    coordinators_group_id: Mapped[str | None] = mapped_column(String, nullable=True)
    coordinators_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("id = 'instance'", name="ck_issue_triage_rubric_singleton"),
        CheckConstraint("enabled = (enabled_at IS NOT NULL)", name="ck_issue_triage_rubric_enabled_at"),
    )
