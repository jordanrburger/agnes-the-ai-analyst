"""``google_group_sync_state`` — per-user Workspace group sync clock
(migration ``0175_google_group_sync_state``).

PG-ONLY (A3 PG-first ratchet). Read and written by
``src/repositories/google_group_sync_state_pg.py`` through
``src.repositories.google_group_sync_state_repo()``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class GoogleGroupSyncState(Base):
    """One row per user. ``attempted_at`` moves on every attempt (and is the
    cross-replica claim), ``synced_at`` only when the sync applied."""

    __tablename__ = "google_group_sync_state"

    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    # When the fetch behind the currently applied snapshot started (DB clock):
    # a write whose fetch started earlier is refused (last fetch wins).
    applied_fetch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Set only by a Google OAuth sign-in — the provenance the request-path
    # resync requires (the explicit refresh endpoint writes rows too).
    google_sign_in: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
