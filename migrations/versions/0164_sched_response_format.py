"""``agent_schedules.response_format`` — structured-output request per schedule.

A scheduled agent run had no way to ask for structured output, so nothing
durable could survive between two runs of the same schedule — every run
started blind. The direct, synchronous ``POST /api/v1/agents/{slug}/
responses`` API already accepts ``response_format`` (see
``migrations/versions/0121_agent_runs.py``'s ``outcome_json``); this column
is the same request, carried on a schedule instead of a single call, so the
worker can validate the scheduled run's answer and persist it to
``agent_runs.outcome_json`` for a LATER run to read back.

Same shape as ``AgentResponseRequest.response_format``
(``app/api/agent_runtime.py``): ``{"type": "json_schema", "schema": {...}}``,
nullable, no default.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
``agent_schedules`` is a frozen pre-A3 DuckDB<->Postgres pair
(``migrations/versions/0068_agent_schedules_v120.py`` / ``src/db.py``'s
``_v119_to_v120``), and the freeze does not care whether the table predates
the ratchet — a genuine schema change on an existing pair is still
Alembic-only, no matching ``_vN_to_v(N+1)`` step in ``src/db.py``.
``src/models/agents.py``'s ``AgentSchedule`` (``Base.metadata``) gains the
matching column so ``test_no_model_migration_drift`` stays green — the ORM
model exists for this table even though the repository itself reads/writes
through raw ``sa.text(...)`` rather than the ORM session.

Revision ID: 0164_sched_response_format
Revises: 0163_artifact_code_review_reruns
Create Date: 2026-09-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0164_sched_response_format"
down_revision: str | Sequence[str] | None = "0163_artifact_code_review_reruns"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_schedules", sa.Column("response_format", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_schedules", "response_format")
