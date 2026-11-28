from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, PrimaryKeyConstraint, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ArtifactResponseReceipt(Base):
    __tablename__ = "artifact_response_receipts"
    __table_args__ = (
        PrimaryKeyConstraint("artifact_id", "reader_kind", "reader_id", "ref", name="pk_artifact_response_receipts"),
        CheckConstraint("reader_kind IN ('g', 'u')", name="ck_artifact_response_receipts_kind"),
        CheckConstraint("version_number > 0", name="ck_artifact_response_receipts_version"),
        Index(
            "ix_artifact_response_receipts_reader",
            "reader_kind",
            "reader_id",
            "artifact_id",
            "version_number",
            "page_key",
            "created_at",
        ),
        Index("ix_artifact_response_receipts_created", "created_at"),
    )

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    reader_kind: Mapped[str] = mapped_column(String, nullable=False)
    reader_id: Mapped[str] = mapped_column(String, nullable=False)
    ref: Mapped[str] = mapped_column(String, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    page_key: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
