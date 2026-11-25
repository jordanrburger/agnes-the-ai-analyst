from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ExtractionCoverage(Base):
    __tablename__ = "extraction_coverage"

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    connection_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    file_id: Mapped[str] = mapped_column(
        sa.String, sa.ForeignKey("corpus_files.id", ondelete="CASCADE"), nullable=False
    )
    content_sha256: Mapped[str] = mapped_column(sa.String, nullable=False)
    job_id: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="")
    chars: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    units: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    rows: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    rows_quoted: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    rows_tied: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    flagged_units: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    flag_counts: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False)
    flags: Mapped[list] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False)
    tables: Mapped[list] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False)
    parts: Mapped[list] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False)
    second_pass: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        sa.UniqueConstraint("connection_id", "file_id", "content_sha256", "job_id", name="uq_extraction_coverage_key"),
        sa.Index("idx_extraction_coverage_file", "file_id", "created_at"),
        sa.Index("idx_extraction_coverage_job", "job_id"),
    )
