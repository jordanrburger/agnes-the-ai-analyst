"""``session_facets`` — one row per analysed conversation (design 2026-09-14).

PG-ONLY under the A3 PG-first ratchet (``CLAUDE.md`` -> "Dual-backend
discipline"): no ``src/repositories/session_facets.py`` DuckDB sibling, no
``src/db.py`` step, registered ``PG``-only in ``src.repositories._REGISTRY``.
On a DuckDB-backed instance ``session_facets_repo()`` raises
``RequiresPostgresBackend`` and the app-wide handler answers a typed ``501``.

Primary key is ``(source, thread_id)`` — the natural pair, not a hash. The
two corpora mint ids independently, so ``source`` is what keeps an analyst
session and a chat thread from colliding on the same id.

``conversation_end`` is load-bearing beyond reporting: it is the cache key.
A driver skips a conversation whose stored ``conversation_end`` matches the
live one and reprocesses it when it moved.

Every ``server_default`` below mirrors the literal in
``migrations/versions/0122_session_facets.py`` exactly — ``compare_server_
default=True`` in ``tests/db_pg/test_alembic_roundtrip.py`` diffs the two,
so a client-side-only ``default=`` here (with no ``server_default``) reads
as drift even though the column's *type* and *nullability* already agree.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Index, Integer, String, Text, false, text, true
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base
from src.models.brain_testing import TestRunTagged


class SessionFacet(TestRunTagged, Base):
    __tablename__ = "session_facets"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)

    conversation_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    extracted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    model: Mapped[str] = mapped_column(String, nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, nullable=False)

    # -- deterministic --------------------------------------------------
    conversation_language: Mapped[str | None] = mapped_column(String, nullable=True)
    contains_code: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    tools_used: Mapped[list | None] = mapped_column(JSON, nullable=True)
    tool_count_by_name: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    knowledge_signals: Mapped[list | None] = mapped_column(JSON, nullable=True)
    brain_definitions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    tool_error_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    tool_error_count_by_name: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    failure_signatures: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_message_role: Mapped[str | None] = mapped_column(String, nullable=True)
    assistant_responded_after_last_tool: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    final_assistant_message_complete: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=true())
    is_very_short_conversation: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    is_very_long_conversation: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    abandonment_risk_score: Mapped[float] = mapped_column(Float, nullable=False, server_default=text("0"))
    is_probe: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    correct_refusal: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    # -- LLM-extracted --------------------------------------------------
    task_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_label: Mapped[str | None] = mapped_column(Text, nullable=True)
    task_category: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome_type: Mapped[str | None] = mapped_column(String, nullable=True)
    improvement_suggestion: Mapped[str | None] = mapped_column(Text, nullable=True)
    conversation_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    user_acknowledgment: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    follow_up_question: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    task_completed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    estimated_satisfaction: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_sentiment: Mapped[str | None] = mapped_column(String, nullable=True)
    task_success_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    explicit_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: The model's OWN failure verdict, never rewritten by reconciliation
    #: (migration 0136). The ``failure_type``/``failure_detail`` below are
    #: whichever rule won, so they cannot answer "what did the model say" —
    #: which is precisely what the late-feedback sweep needs when it
    #: re-applies Rule 1 to a stored row without an LLM call. NULL on rows
    #: extracted before 0136; the sweep falls back to the reconciled fields
    #: for those.
    llm_failure_type: Mapped[str | None] = mapped_column(String, nullable=True)
    llm_failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)

    #: Newest ``chat_message_feedback.updated_at`` the writer of this row
    #: observed (migration 0136). This is what ORDERS two verdicts that both
    #: say ``explicit_feedback`` — an extraction that snapshotted one thumb
    #: and a sweep that saw the thumb replacing it are indistinguishable by
    #: ``success_signal_source`` alone. NULL orders below every timestamp: no
    #: feedback seen, an analyst-corpus row, or a row predating 0136.
    feedback_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # -- reconciled -----------------------------------------------------
    task_succeeded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    failure_type: Mapped[str | None] = mapped_column(String, nullable=True)
    failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    failure_category: Mapped[str | None] = mapped_column(String, nullable=True)
    is_technical_failure: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    success_signal_source: Mapped[str | None] = mapped_column(String, nullable=True)
    reconcile_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    agnes_release: Mapped[str | None] = mapped_column(String, nullable=True)

    # -- carried through for aggregation without a join -----------------
    turn_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    message_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tool_call_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_cost: Mapped[float | None] = mapped_column(Float, nullable=True)

    __table_args__ = (
        # The aggregate page: a time window, optionally segmented by corpus.
        Index("ix_session_facets_source_start", "source", "conversation_start"),
        # The drivers' cache read: every (thread_id, conversation_end) in a corpus.
        Index("ix_session_facets_source_end", "source", "conversation_end"),
    )
