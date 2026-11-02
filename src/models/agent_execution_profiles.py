"""One agent's execution profile (``agent_execution_profiles``).

§E of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``:
the owner's narrowing of how this agent's runs execute — sandbox template,
extra egress hosts (kai engine only), max turns, per-tool timeout and a
per-run USD budget. Every value is bounded by the operator's
``agents.execution`` policy (``app/agent_execution_policy.py``), refused above
a ceiling at write time and clamped to the current ceiling at enforcement
time.

One row per agent (``agent_id`` is the primary key). No row, or a row that
sets nothing, means "instance defaults" — the API deletes the row rather than
storing an all-empty one.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
no ``src/db.py`` ladder step and no DuckDB sibling. Agents are soft-deleted,
so the ``ON DELETE CASCADE`` covers a hard delete only; the soft-delete path
removes the row through ``app/api/agents_admin.py::_cascade_delete_agent_resources``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class AgentExecutionProfile(Base):
    __tablename__ = "agent_execution_profiles"

    agent_id: Mapped[str] = mapped_column(String, ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    #: Must be in ``agents.execution.allowed_templates``; NULL = the default image.
    sandbox_template: Mapped[str | None] = mapped_column(String, nullable=True)
    #: JSON list of hostnames, each matching ``agents.execution.allowed_egress_hosts``.
    egress_allow: Mapped[str] = mapped_column(Text, server_default=text("'[]'"), nullable=False)
    max_turns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_timeout_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_budget_usd: Mapped[float | None] = mapped_column(Numeric(12, 4), nullable=True)
    max_run_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
