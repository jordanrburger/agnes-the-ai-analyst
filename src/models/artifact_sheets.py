from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ArtifactSheetDraft(Base):
    __tablename__ = "artifact_sheet_drafts"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    workbook_xlsx: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    workbook_native: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    engine_version: Mapped[str] = mapped_column(String, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    base_version: Mapped[int] = mapped_column(Integer, nullable=False)
    cell_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    tabs: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    updated_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_by_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    published_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    published_version: Mapped[int | None] = mapped_column(Integer, nullable=True)


class ArtifactSheetDraftChange(Base):
    __tablename__ = "artifact_sheet_draft_changes"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    mutation_id: Mapped[str] = mapped_column(String, nullable=False)
    diff: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    diff_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        PrimaryKeyConstraint("artifact_id", "revision", name="pk_artifact_sheet_draft_changes"),
        UniqueConstraint("artifact_id", "mutation_id", name="uq_artifact_sheet_draft_changes_mutation"),
    )
