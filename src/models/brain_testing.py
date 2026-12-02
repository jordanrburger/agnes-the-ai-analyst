from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, String, text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from src.brain_testing.context import stamp_value
from src.db_pg import Base


class TestRunTagged:
    __test__ = False

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        table = cls.__dict__.get("__table__")
        if table is not None:
            Index(
                f"ix_{table.name}_test_run",
                table.c.test_run_id,
                postgresql_where=text("test_run_id IS NOT NULL"),
            )

    @declared_attr
    def test_run_id(cls) -> Mapped[str | None]:
        return mapped_column(String, nullable=True, default=stamp_value)


class BrainTestData(Base):
    __tablename__ = "brain_test_data"

    run_id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    deleted_by: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (Index("ix_brain_test_data_expiry", "expires_at", postgresql_where=text("deleted_at IS NULL")),)


class BrainTestHeld(TestRunTagged, Base):
    __tablename__ = "brain_test_held"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    effect: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    recipient: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    target_type: Mapped[str | None] = mapped_column(String, nullable=True)
    target_id: Mapped[str | None] = mapped_column(String, nullable=True)
    held_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
