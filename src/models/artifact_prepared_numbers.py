from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    Sequence,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PREPARED_STATES = (
    "active",
    "paused_signin",
    "paused_failures",
    "paused_budget",
    "paused_capacity",
    "paused_inactive",
    "needs_reconsent",
)

GENERATION_SEQUENCE = Sequence("artifact_prepared_consent_generation_seq", metadata=Base.metadata)

_STATE_CHECK = "state IN (" + ", ".join(f"'{state}'" for state in PREPARED_STATES) + ")"


class ArtifactPreparedConsent(Base):
    __tablename__ = "artifact_prepared_consents"
    __table_args__ = (
        PrimaryKeyConstraint("artifact_id", "user_id", name="pk_artifact_prepared_consents"),
        CheckConstraint(_STATE_CHECK, name="ck_artifact_prepared_consents_state"),
        CheckConstraint("generation >= 1", name="ck_artifact_prepared_consents_generation"),
        Index("ix_artifact_prepared_consents_user", "user_id"),
    )

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    computation_digest: Mapped[str] = mapped_column(Text, nullable=False)
    data_mode: Mapped[str] = mapped_column(Text, nullable=False)
    credential_identity: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_ids: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'[]'"))
    state: Mapped[str] = mapped_column(Text, nullable=False)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_call_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_open_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_on: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ArtifactPreparedResult(Base):
    __tablename__ = "artifact_prepared_results"
    __table_args__ = (
        PrimaryKeyConstraint("artifact_id", "user_id", name="pk_artifact_prepared_results"),
        ForeignKeyConstraint(
            ["artifact_id", "user_id"],
            ["artifact_prepared_consents.artifact_id", "artifact_prepared_consents.user_id"],
            ondelete="CASCADE",
            name="fk_artifact_prepared_results_consent",
        ),
        CheckConstraint("expires_at > computed_at", name="ck_artifact_prepared_results_expiry"),
        Index("ix_artifact_prepared_results_expires", "expires_at"),
    )

    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    consent_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    binding_digest: Mapped[str] = mapped_column(Text, nullable=False)
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    key_version: Mapped[int] = mapped_column(Integer, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
