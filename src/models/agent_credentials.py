"""A credential an agent holds in its own right (``agent_credentials``).

§A of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
Before this table an agent forwarded every upstream call under its OWNER's
credential. One row binds one secret to one target:

- ``binding_kind='mcp_source'`` — ``binding_ref`` is an ``mcp_sources.id``;
  the passthrough forward uses this secret instead of the owner's.
- ``binding_kind='git'`` — ``binding_ref`` is a git host alias
  (``github.com``); ``config_json`` carries ``{"allowed_repos": [...]}``.

``secret_value_enc`` is a Fernet token over an envelope that names the row's
own agent/kind/ref — see ``src/repositories/agent_credentials_pg.py``.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling
(``migrations/versions/0148_agent_credentials.py``).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentCredential(Base):
    """One secret an agent holds for one binding target."""

    __tablename__ = "agent_credentials"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    binding_kind: Mapped[str] = mapped_column(String, nullable=False)
    binding_ref: Mapped[str] = mapped_column(String, nullable=False)
    secret_value_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    config_json: Mapped[str] = mapped_column(Text, server_default=text("'{}'"), nullable=False)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    #: The last writer (a rotation replaces the value but not ``created_by``).
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["agent_id"],
            ["agents.id"],
            name="fk_agent_credentials_agent",
            ondelete="CASCADE",
        ),
        # Mirrors src.agent_credentials.BINDING_KINDS.
        CheckConstraint(
            "binding_kind IN ('mcp_source', 'git')",
            name="ck_agent_credentials_binding_kind",
        ),
        UniqueConstraint(
            "agent_id",
            "binding_kind",
            "binding_ref",
            name="uq_agent_credentials_binding",
        ),
    )
