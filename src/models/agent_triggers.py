"""Inbound agent triggers — signed webhooks that start an agent run.

§C of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
Migration: ``migrations/versions/0150_agent_triggers.py``.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentTrigger(Base):
    """One inbound trigger on an agent.

    ``id`` is a uuid4 hex and doubles as the unguessable half of the public
    fire URL (``/api/v1/triggers/{id}/fire``) — keyed on the id, not the
    slug, because slugs are unique per owner only. ``secret_enc`` is the
    Fernet-encrypted signing secret: encrypted rather than hashed because
    verifying an HMAC needs the key.
    """

    __tablename__ = "agent_triggers"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("agents.id", ondelete="CASCADE", name="fk_agent_triggers_agent"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    #: ``agnes`` | ``github`` | ``linear`` — which signature scheme a delivery
    #: must carry (``src/agent_triggers.py::verify_delivery``).
    verifier: Mapped[str] = mapped_column(String, nullable=False)
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    #: JSON list of accepted event types; ``[]`` accepts every event.
    event_filter: Mapped[str] = mapped_column(Text, server_default=text("'[]'"), nullable=False)
    payload_filter: Mapped[str] = mapped_column(Text, server_default=text("'[]'"), nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("TRUE"), nullable=False)
    rate_limit_per_hour: Mapped[int] = mapped_column(Integer, server_default=text("60"), nullable=False)
    last_fired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    created_by: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (
        CheckConstraint("verifier IN ('agnes', 'github', 'linear')", name="ck_agent_triggers_verifier"),
        UniqueConstraint("agent_id", "name", name="uq_agent_triggers_agent_name"),
    )


class AgentTriggerDelivery(Base):
    """One received delivery: dedupe key, rate-limit count, history row.

    ``status`` is ``accepted`` | ``ignored`` | ``rate_limited`` |
    ``render_failed`` | ``failed``. Only an ``accepted`` row makes a
    redelivery a duplicate — a delivery refused for a transient reason may be
    retried by its sender. Pruned after 30 days.
    """

    __tablename__ = "agent_trigger_deliveries"

    trigger_id: Mapped[str] = mapped_column(
        String,
        ForeignKey("agent_triggers.id", ondelete="CASCADE", name="fk_agent_trigger_deliveries_trigger"),
        primary_key=True,
    )
    delivery_id: Mapped[str] = mapped_column(String, primary_key=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    status: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("idx_agent_trigger_deliveries_trigger_received", "trigger_id", "received_at"),
        Index("idx_agent_trigger_deliveries_received", "received_at"),
    )
