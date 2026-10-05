from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    Sequence,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

CREDENTIAL_GENERATION_SEQ = Sequence("source_user_credentials_generation_seq")


class SourceUserCredential(Base):
    __tablename__ = "source_user_credentials"

    connection_key: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    access_token_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    refresh_token_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scopes: Mapped[str | None] = mapped_column(Text, nullable=True)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    display_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    generation: Mapped[int] = mapped_column(
        Integer, CREDENTIAL_GENERATION_SEQ, nullable=False, server_default=CREDENTIAL_GENERATION_SEQ.next_value()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class SourceOAuthFlow(Base):
    __tablename__ = "source_oauth_flows"

    nonce: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    connection_key: Mapped[str] = mapped_column(String, nullable=False)
    code_verifier_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class BigQueryEnforcementEpoch(Base):
    __tablename__ = "bigquery_enforcement_epoch"
    __table_args__ = (CheckConstraint("id = 1", name="ck_bigquery_enforcement_epoch_single_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    token: Mapped[str] = mapped_column(String, nullable=False)
    epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))


class MaterializedResultBases(Base):
    __tablename__ = "materialized_result_bases"

    table_id: Mapped[str] = mapped_column(String, ForeignKey("table_registry.id", ondelete="CASCADE"), primary_key=True)
    source_bases: Mapped[list[Any] | None] = mapped_column(JSONB, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
