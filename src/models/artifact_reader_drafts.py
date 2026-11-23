from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, PrimaryKeyConstraint, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ArtifactReaderDraft(Base):
    __tablename__ = "artifact_reader_drafts"
    __table_args__ = (
        PrimaryKeyConstraint(
            "artifact_id", "version_number", "page_key", "reader_kind", "reader_id", name="pk_artifact_reader_drafts"
        ),
        CheckConstraint("reader_kind IN ('g', 'u')", name="ck_artifact_reader_drafts_kind"),
        CheckConstraint("version_number > 0", name="ck_artifact_reader_drafts_version"),
        Index("ix_artifact_reader_drafts_reader", "reader_kind", "reader_id", "artifact_id"),
        Index("ix_artifact_reader_drafts_updated", "updated_at"),
    )

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    page_key: Mapped[str] = mapped_column(String, nullable=False)
    reader_kind: Mapped[str] = mapped_column(String, nullable=False)
    reader_id: Mapped[str] = mapped_column(String, nullable=False)
    fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
