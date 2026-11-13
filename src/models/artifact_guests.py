from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

GUEST_LEVELS: tuple[str, ...] = ("read", "contribute")


class ArtifactGuest(Base):
    __tablename__ = "artifact_guests"
    __table_args__ = (
        CheckConstraint("level IN ('read', 'contribute')", name="ck_artifact_guests_level"),
        CheckConstraint(
            "char_length(email_canonical) BETWEEN 3 AND 254 AND email_canonical = lower(email_canonical)",
            name="ck_artifact_guests_email",
        ),
        CheckConstraint("char_length(display_name) BETWEEN 1 AND 120", name="ck_artifact_guests_name"),
        CheckConstraint("generation >= 0", name="ck_artifact_guests_generation"),
        Index("uq_artifact_guests_artifact_email", "artifact_id", "email_canonical", unique=True),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    email_canonical: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    level: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invited_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    last_sign_in_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))


class ArtifactGuestChallenge(Base):
    __tablename__ = "artifact_guest_challenges"
    __table_args__ = (
        CheckConstraint("attempts >= 0", name="ck_artifact_guest_challenges_attempts"),
        Index("ix_artifact_guest_challenges_guest_created", "guest_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    guest_id: Mapped[str] = mapped_column(String, ForeignKey("artifact_guests.id", ondelete="CASCADE"), nullable=False)
    link_verifier: Mapped[str] = mapped_column(Text, nullable=False)
    code_verifier: Mapped[str] = mapped_column(Text, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False)


class ArtifactGuestEpoch(Base):
    __tablename__ = "artifact_guest_epoch"
    __table_args__ = (
        CheckConstraint("id = 1", name="ck_artifact_guest_epoch_single_row"),
        CheckConstraint("epoch >= 0", name="ck_artifact_guest_epoch_epoch"),
    )

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    observed_on: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class ArtifactGuestInvite(Base):
    __tablename__ = "artifact_guest_invites"
    __table_args__ = (
        Index("ix_artifact_guest_invites_inviter", "invited_by", "created_at"),
        Index("ix_artifact_guest_invites_artifact", "artifact_id", "created_at"),
        Index("ix_artifact_guest_invites_recipient", "artifact_id", "email_canonical", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    invited_by: Mapped[str] = mapped_column(String, nullable=False)
    email_canonical: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
