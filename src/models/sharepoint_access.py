from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import BigInteger, CheckConstraint, DateTime, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SpContentDependency(Base):
    __tablename__ = "sp_content_dependencies"

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(always=False), primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String, nullable=False)
    subject_id: Mapped[str] = mapped_column(Text, nullable=False)
    record_kind: Mapped[str] = mapped_column(String, nullable=False)
    corpus_file_id: Mapped[str | None] = mapped_column(String, nullable=True)
    sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        CheckConstraint(
            "subject_kind IN ('digest_version', 'memory_revision', 'agent_memory', 'chat_turn')",
            name="ck_sp_content_dependencies_subject_kind",
        ),
        CheckConstraint(
            "record_kind IN ('legacy', 'none', 'file')",
            name="ck_sp_content_dependencies_record_kind",
        ),
        Index(
            "uq_sp_content_dependencies_subject",
            "subject_kind",
            "subject_id",
            unique=True,
            postgresql_where=text("corpus_file_id IS NULL"),
        ),
        Index(
            "uq_sp_content_dependencies_subject_file",
            "subject_kind",
            "subject_id",
            "corpus_file_id",
            unique=True,
            postgresql_where=text("corpus_file_id IS NOT NULL"),
        ),
    )
