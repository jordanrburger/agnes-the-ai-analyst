from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class KnowledgeRepositoryLease(Base):
    __tablename__ = "knowledge_repository_leases"
    __table_args__ = (
        sa.CheckConstraint(
            "holder_kind IS NULL OR holder_kind IN ('laptop', 'agnes')",
            name="ck_knowledge_repository_leases_holder_kind",
        ),
    )

    user_id: Mapped[str] = mapped_column(
        sa.String,
        sa.ForeignKey(
            "knowledge_repositories.user_id", name="fk_knowledge_repository_leases_repository", ondelete="CASCADE"
        ),
        primary_key=True,
    )
    holder_kind: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    holder_ref: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    holder_label: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    token_hash: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    generation: Mapped[int] = mapped_column(sa.BigInteger, server_default=sa.text("0"), nullable=False)
    acquired_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
