"""Unattended tool approvals — which tools an agent's owner lets run without a
card in runs nobody is watching.

§B of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
One row per ``(agent, grant_key)``; the grammar of ``grant_key`` lives in
``app/chat/tool_approvals.py`` (``tool:<tool_id>`` / ``source:<source_id>`` /
``agnes:<foundation_tool>``). Named *approvals*, never "grants":
``tool_grants`` already exists and means group authorization — an approval
only skips the interactive card, it never widens what the agent may call.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, PrimaryKeyConstraint, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentToolApproval(Base):
    """One pre-approved tool (or source, or foundation tool) for one agent."""

    __tablename__ = "agent_tool_approvals"

    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), nullable=False)
    grant_key: Mapped[str] = mapped_column(String, nullable=False)
    #: ``users.id`` of the owner who approved it — a human, on a session token.
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (PrimaryKeyConstraint("agent_id", "grant_key", name="pk_agent_tool_approvals"),)
