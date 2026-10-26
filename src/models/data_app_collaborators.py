from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class DataAppCollaborator(Base):
    __tablename__ = "data_app_collaborators"
    __table_args__ = (
        sa.CheckConstraint("principal_type IN ('user', 'group')", name="ck_data_app_collaborators_principal_type"),
        sa.CheckConstraint("role IN ('collaborator')", name="ck_data_app_collaborators_role"),
        sa.Index("ix_data_app_collaborators_principal", "principal_type", "principal_id"),
    )

    app_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    principal_type: Mapped[str] = mapped_column(sa.String, primary_key=True)
    principal_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    role: Mapped[str] = mapped_column(sa.String, nullable=False, server_default="collaborator")
    granted_by: Mapped[str] = mapped_column(sa.String, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
