from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, LargeBinary, PrimaryKeyConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ArtifactThumb(Base):
    __tablename__ = "artifact_thumbs"
    __table_args__ = (
        PrimaryKeyConstraint("artifact_id", "width", name="pk_artifact_thumbs"),
        CheckConstraint("width BETWEEN 64 AND 1200", name="ck_artifact_thumbs_width"),
    )

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    width: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[str] = mapped_column(String, nullable=False)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    cover_sha256: Mapped[str] = mapped_column(String, nullable=False)
    placeholder: Mapped[str] = mapped_column(String, nullable=False)
    webp: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
