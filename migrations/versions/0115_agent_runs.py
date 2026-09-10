"""agent_runs — one row per agent execution, whatever triggered it.

Wave 1 of ``docs/superpowers/specs/2026-09-09-agent-operations-surface-
design.md``. Before this table the only record of a scheduled run was
``agent_schedules.last_status`` — a DISPATCH status from a closed set of
three (``enqueued``/``backlogged``/``failed_enqueue``), overwritten on every
tick — while the actual outcome sat unjoined across
``jobs.payload_json['result']``, the resulting ``chat_sessions`` row and
``llm_usage``. So "what did my agents do and how did it go" had no data
model to answer from, and every surface the design note proposes is a
projection of this row.

``agent_schedules.last_status``/``last_job_id`` are deliberately KEPT and
demoted to a cache of the newest run for that schedule, so the existing
builder UI keeps working untouched.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
a brand-new app-state table is Alembic-only, with no matching
``_vN_to_v(N+1)`` step in ``src/db.py`` and no DuckDB repository sibling. On
a DuckDB-backed instance ``agent_runs_repo()`` raises
``RequiresPostgresBackend`` and the app-wide handler turns it into a typed
``501``; the write path treats that as best-effort and never lets it break
the run it was describing.

Indexes: unlike the pre-A3 DuckDB-shaped tables in this cluster (see the
``_v94_to_v95`` ART-index incident note in ``src/db.py``, which is why
``agents``/``agent_schedules`` carry none), this table exists only on
Postgres and is read by two hot access paths — one agent's runs newest-first,
and "what needs me" across an owner's agents — so both get a real index.

Revision ID: 0115_agent_runs
Revises: 0114_corpus_chunks_tsv
Create Date: 2026-09-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0115_agent_runs"
down_revision: str | None = "0114_corpus_chunks_tsv"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "agent_runs" in set(insp.get_table_names()):
        return
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), nullable=False),
        # Whose authority the run held. Kept alongside `triggered_by_user_id`
        # (who CAUSED it) because they differ: a delegated run is caused by
        # the original caller but still runs under the agent's own owner.
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("trigger_kind", sa.String(), nullable=False),
        # Schedule id | inbound trigger id | delegating session id | NULL.
        sa.Column("trigger_ref", sa.String(), nullable=True),
        sa.Column("triggered_by_user_id", sa.String(), nullable=True),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("job_id", sa.String(), nullable=True),
        # The chat session, so the transcript stays reachable from the run.
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("outcome_json", sa.JSON(), nullable=True),
        sa.Column("attention_reason", sa.Text(), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_by", sa.String(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("tokens_input", sa.BigInteger(), nullable=True),
        sa.Column("tokens_output", sa.BigInteger(), nullable=True),
        sa.Column("tokens_cache_read", sa.BigInteger(), nullable=True),
        sa.Column("tokens_cache_creation", sa.BigInteger(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("duration_ms", sa.BigInteger(), nullable=True),
    )
    # One agent's runs, newest first — the per-agent runs table.
    op.create_index("ix_agent_runs_agent_started", "agent_runs", ["agent_id", "started_at"])
    # "What needs me", across every agent one owner has.
    op.create_index("ix_agent_runs_owner_status", "agent_runs", ["owner_user_id", "status"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "agent_runs" not in set(insp.get_table_names()):
        return
    existing = {ix["name"] for ix in insp.get_indexes("agent_runs")}
    if "ix_agent_runs_owner_status" in existing:
        op.drop_index("ix_agent_runs_owner_status", table_name="agent_runs")
    if "ix_agent_runs_agent_started" in existing:
        op.drop_index("ix_agent_runs_agent_started", table_name="agent_runs")
    op.drop_table("agent_runs")
