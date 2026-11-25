from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class KnowledgeRepositoryShareStop(Base):
    __tablename__ = "knowledge_repository_share_stops"
    __table_args__ = (
        sa.CheckConstraint(
            "write_back IN ('pending', 'written', 'not_mirrored', 'not_requested', 'skipped')",
            name="ck_knowledge_repository_share_stops_write_back",
        ),
        sa.Index(
            "idx_knowledge_repository_share_stops_open",
            "user_id",
            postgresql_where=sa.text("cleared_at IS NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        sa.String,
        sa.ForeignKey(
            "knowledge_repositories.user_id", name="fk_knowledge_repository_share_stops_repository", ondelete="CASCADE"
        ),
        nullable=False,
    )
    glob: Mapped[str] = mapped_column(sa.String, nullable=False)
    principal: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    surface: Mapped[str] = mapped_column(sa.String, nullable=False)
    write_back: Mapped[str] = mapped_column(sa.String, nullable=False)
    written_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    cleared_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
