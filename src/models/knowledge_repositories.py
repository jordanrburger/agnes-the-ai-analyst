from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class KnowledgeRepository(Base):
    __tablename__ = "knowledge_repositories"

    user_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
    )
    head_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, server_default=sa.text("0"), nullable=False)
    last_push_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    indexed_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    local_only_paths: Mapped[Any] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False)
    lease_enforced_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
