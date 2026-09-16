"""session_facets — one row per analysed conversation.

Increment 1 of ``docs/superpowers/specs/2026-09-14-session-analysis-facet-
extraction-design.md``. Before this table Agnes could list conversations and
price them, but could say nothing about what they were FOR or whether they
worked.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic-only, with no matching ``_vN_to_v(N+1)`` step in ``src/db.py`` and no
DuckDB repository sibling.

Indexes: the aggregate page filters on a time window and segments by source,
and the incremental drivers read ``(source, conversation_end)`` for every
conversation in a corpus on every tick. Both get a real index — this table is
Postgres-only, so the DuckDB ART-index caveat that keeps sibling tables
index-free does not apply.

Revision ID: 0122_session_facets
Revises: 0121_agent_runs
Create Date: 2026-09-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0122_session_facets"
down_revision: str | None = "0121_agent_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "session_facets" in set(insp.get_table_names()):
        return
    op.create_table(
        "session_facets",
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("thread_id", sa.String(), primary_key=True),
        sa.Column("conversation_start", sa.DateTime(timezone=True), nullable=True),
        # Also the incremental cache key: unchanged means skip.
        sa.Column("conversation_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("conversation_language", sa.String(), nullable=True),
        sa.Column("contains_code", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tools_used", sa.JSON(), nullable=True),
        sa.Column("tool_count_by_name", sa.JSON(), nullable=True),
        sa.Column("tool_error_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_message_role", sa.String(), nullable=True),
        sa.Column("assistant_responded_after_last_tool", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("final_assistant_message_complete", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("is_very_short_conversation", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_very_long_conversation", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("abandonment_risk_score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("task_summary", sa.Text(), nullable=True),
        sa.Column("task_label", sa.Text(), nullable=True),
        sa.Column("task_category", sa.String(), nullable=True),
        sa.Column("outcome_type", sa.String(), nullable=True),
        sa.Column("improvement_suggestion", sa.Text(), nullable=True),
        sa.Column("conversation_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("user_acknowledgment", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("follow_up_question", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("task_completed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("estimated_satisfaction", sa.Integer(), nullable=True),
        sa.Column("user_sentiment", sa.String(), nullable=True),
        sa.Column("task_success_confidence", sa.Float(), nullable=True),
        sa.Column("explicit_feedback", sa.Text(), nullable=True),
        sa.Column("task_succeeded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("failure_type", sa.String(), nullable=True),
        sa.Column("failure_detail", sa.Text(), nullable=True),
        sa.Column("failure_category", sa.String(), nullable=True),
        sa.Column("is_technical_failure", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("success_signal_source", sa.String(), nullable=True),
        sa.Column("turn_count", sa.Integer(), nullable=True),
        sa.Column("message_count", sa.Integer(), nullable=True),
        sa.Column("tool_call_count", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("total_cost", sa.Float(), nullable=True),
    )
    # The aggregate page: a time window, optionally segmented by corpus.
    op.create_index(
        "ix_session_facets_source_start",
        "session_facets",
        ["source", "conversation_start"],
    )
    # The drivers' cache read: every (thread_id, conversation_end) in a corpus.
    op.create_index(
        "ix_session_facets_source_end",
        "session_facets",
        ["source", "conversation_end"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "session_facets" not in set(insp.get_table_names()):
        return
    existing = {ix["name"] for ix in insp.get_indexes("session_facets")}
    if "ix_session_facets_source_end" in existing:
        op.drop_index("ix_session_facets_source_end", table_name="session_facets")
    if "ix_session_facets_source_start" in existing:
        op.drop_index("ix_session_facets_source_start", table_name="session_facets")
    op.drop_table("session_facets")
