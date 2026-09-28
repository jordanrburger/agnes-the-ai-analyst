"""SQLAlchemy model for ``chat_uploads`` (migration 0164, TEAG-212).

Mirrors ``migrations/versions/0164_chat_upload_visibility.py`` exactly —
see that migration's docstring for why the table exists (per-chat upload
visibility, scoping delivery instead of the old flat shared uploads pool).
PG-only (A3 ratchet): no DuckDB sibling.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, Index, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ChatUpload(Base):
    """One uploaded file's ownership and cross-chat visibility set."""

    __tablename__ = "chat_uploads"
    __table_args__ = (
        UniqueConstraint("owner_email", "filename", name="uq_chat_uploads_owner_filename"),
        Index("ix_chat_uploads_owner", "owner_email"),
        Index("ix_chat_uploads_visible_gin", "visible_chat_ids", postgresql_using="gin"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_email: Mapped[str] = mapped_column(String, nullable=False)
    owner_chat_id: Mapped[str | None] = mapped_column(String, nullable=True)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    visible_chat_ids: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
