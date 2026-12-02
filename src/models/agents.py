"""SQLAlchemy models for the agent profiles + agent-as-API cluster (DuckDB v100/v101/v102/v120).

Mirrors:
  - ``agents``                  (src/db.py, v100)
  - ``agent_scope``              (src/db.py, v100)
  - ``llm_usage``                (src/db.py, v100)
  - ``agent_scope_snapshots``    (src/db.py, v100)
  - ``idempotency_keys``         (src/db.py, v100)
  - ``agent_webhooks``           (src/db.py, v101)
  - ``agent_artifacts``          (src/db.py, v101)
  - ``agent_memories``           (src/db.py, v102)
  - ``agent_schedules``          (src/db.py, v120)

and the Alembic migrations ``migrations/versions/0048_agents_v101.py`` /
``migrations/versions/0048_agent_webhooks_artifacts_v101.py`` /
``migrations/versions/0050_agent_memories_v103.py`` /
``migrations/versions/0068_agent_schedules_v120.py``. This is the schema
foundation for agent profiles + agent-as-API
(docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md);
``agent_schedules`` adds scheduled runs on top of it
(docs/superpowers/specs/2026-08-17-agent-schedules-design.md).

No secondary indexes on any of these tables — see the ``_v94_to_v95``
DuckDB ART-index incident note in ``src/db.py``.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class Agent(Base):
    """Owner-scoped agent profile — name/prompt/model + per-surface scope
    modes (plugins/connections/tables/memory) that later tasks resolve into
    an effective scope at request time."""

    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    slug: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    token_budget_monthly: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    plugins_mode: Mapped[str] = mapped_column(String, server_default=text("'all'"), nullable=False)
    connections_mode: Mapped[str] = mapped_column(String, server_default=text("'all'"), nullable=False)
    tables_mode: Mapped[str] = mapped_column(String, server_default=text("'all'"), nullable=False)
    memory_mode: Mapped[str] = mapped_column(String, server_default=text("'all'"), nullable=False)
    memory_write_mode: Mapped[str] = mapped_column(String, server_default=text("'propose'"), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    graph_mode: Mapped[str] = mapped_column(String, server_default=text("'all'"), nullable=False)
    runtime: Mapped[str] = mapped_column(String, server_default=text("'sandbox'"), nullable=False)
    run_review: Mapped[str] = mapped_column(String, server_default=text("'off'"), nullable=False)
    allow_in_channels: Mapped[bool] = mapped_column(Boolean, server_default=text("FALSE"), nullable=False)
    memory_auto_notice_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # v110: paper-theme agent-builder superset. role/tone/greeting are authored
    # profile fields; knowledge/plugins/surfaces are opaque id-list JSON the
    # builder owns (never joined in SQL); status is the builder's draft|ready
    # lifecycle. The builder maps created_by→owner_user_id and
    # instructions→system_prompt, so those reuse the columns above.
    role: Mapped[str | None] = mapped_column(String, nullable=True)
    tone: Mapped[str | None] = mapped_column(String, server_default=text("'concise'"), nullable=True)
    greeting: Mapped[str | None] = mapped_column(Text, nullable=True)
    knowledge: Mapped[str | None] = mapped_column(Text, server_default=text("'[]'"), nullable=True)
    plugins: Mapped[str | None] = mapped_column(Text, server_default=text("'[]'"), nullable=True)
    surfaces: Mapped[str | None] = mapped_column(Text, server_default=text("'{}'"), nullable=True)
    status: Mapped[str | None] = mapped_column(String, server_default=text("'draft'"), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    parent_agent_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True, index=True
    )
    unit_path: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        UniqueConstraint("owner_user_id", "slug", name="uq_agents_owner_slug"),
        CheckConstraint("graph_mode IN ('all', 'none')", name="ck_agents_graph_mode"),
        CheckConstraint("runtime IN ('sandbox', 'tools')", name="ck_agents_runtime"),
        CheckConstraint("run_review IN ('off', 'background', 'always')", name="ck_agents_run_review"),
    )


class AgentScope(Base):
    """Explicit scope grant — one row per (agent, item_type, item_id) the
    agent may access when its corresponding *_mode is not 'all'."""

    __tablename__ = "agent_scope"

    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    item_type: Mapped[str] = mapped_column(String, nullable=False)
    item_id: Mapped[str] = mapped_column(String, nullable=False)
    # Remediation Track C, task C2.1: the user id who wrote this row — PG-only
    # under the A3 ratchet (migrations/versions/
    # 0073_agent_scope_granted_by.py), no DuckDB counterpart / no SCHEMA_VERSION
    # bump. Feeds the D-C2 staged authority split (task C2.2): admin-granted
    # rows resolve unconditioned, self-granted rows resolve narrowed to the
    # granter's own live access.
    granted_by: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (PrimaryKeyConstraint("agent_id", "item_type", "item_id", name="pk_agent_scope"),)


class LlmUsage(Base):
    """Per-call token accounting, optionally attributed to an agent."""

    __tablename__ = "llm_usage"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Remediation Track C, task C2.4: WHICH caller incurred this row — PG-only
    # under the A3 ratchet (migrations/versions/
    # 0074_llm_usage_caller_user_id.py), no DuckDB counterpart / no
    # SCHEMA_VERSION bump. Distinct from `user_id` above (unchanged: the
    # agent's owner) — a shared agent (C2.3) can be run by many callers, and
    # this is what lets `GET /api/v1/agents/{slug}/usage` report a per-caller
    # breakdown while budget enforcement stays keyed on `agent_id` alone.
    caller_user_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, server_default=text("0"), nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, server_default=text("0"), nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger, server_default=text("0"), nullable=True)
    cache_creation_tokens: Mapped[int | None] = mapped_column(BigInteger, server_default=text("0"), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )


class AgentScopeSnapshot(Base):
    """Audit trail of the effective scope actually applied to a session,
    resolved from the agent's mode settings + agent_scope grants at the
    time the session started."""

    __tablename__ = "agent_scope_snapshots"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    effective_scope: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )


class IdempotencyKey(Base):
    """Idempotent-replay storage for the agent-as-API surface — a caller-
    supplied key scoped to (owner_user_id, agent_id) stores the response
    body/status so a retried request with the same key replays the
    original response instead of re-executing."""

    __tablename__ = "idempotency_keys"

    key: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    request_hash: Mapped[str] = mapped_column(String, nullable=False)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (PrimaryKeyConstraint("key", "owner_user_id", "agent_id", name="pk_idempotency_keys"),)


class AgentWebhook(Base):
    """Outbound webhook registration for an agent — HMAC-signed POSTs on
    the subscribed comma-joined ``events`` (e.g. ``job.completed,job.failed``).
    ``secret`` is a random signing secret shown once at create, like a PAT.
    ``consecutive_failures``/``disabled_at`` back the auto-disable-after-N-
    failures policy resolved in a later task."""

    __tablename__ = "agent_webhooks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(String, nullable=False)
    secret: Mapped[str] = mapped_column(String, nullable=False)
    events: Mapped[str] = mapped_column(String, server_default=text("'job.completed,job.failed'"), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("TRUE"), nullable=False)
    consecutive_failures: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )


class AgentArtifact(Base):
    """Metadata row for a file an agent run produced — the blob itself
    lives in the object store under ``object_key``; this table is
    metadata only (filename/size/content-type/md5 for listing + download
    redirects)."""

    __tablename__ = "agent_artifacts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    filename: Mapped[str] = mapped_column(String, nullable=False)
    object_key: Mapped[str] = mapped_column(String, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    md5: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)


class AgentMemory(Base):
    """Per-agent private memory notebook entry (agent-api V1c). ``status``
    lifecycle is ``pending -> active -> archived``; ``owner_user_id`` is
    denormalized off ``agent_id`` for cheap owner-scoped listing."""

    __tablename__ = "agent_memories"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: The chat turn / message this memory was written from (migration
    #: 0117, design 2026-09-08 §3.5) — filled by `remember` from
    #: `chat:turn:{session_id}` at write time. Postgres-only (A3): the
    #: frozen DuckDB backend has no matching columns and drops both values.
    source_turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    source_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    origin: Mapped[str | None] = mapped_column(String, nullable=True)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    replaces_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    written_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    shared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client: Mapped[str | None] = mapped_column(String, nullable=True)
    client_session_id: Mapped[str | None] = mapped_column(String, nullable=True)


class AgentSchedule(Base):
    """A cron-like scheduled run for an agent profile (agent schedules, v120).

    Schedules die with the agent (repo ``delete_for_agent``, called from the
    agent-delete cascade in ``app/api/agents_admin.py``). ``schedule`` uses
    the same grammar as every other schedule in the product
    (``src.scheduler.is_valid_schedule``); ``last_run_at``/``last_status``/
    ``last_job_id`` are set by the ``POST /api/v1/agents/run-due`` sweep —
    terminal job outcomes live on the job + webhooks, not here."""

    __tablename__ = "agent_schedules"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    schedule: Mapped[str] = mapped_column(String, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("TRUE"), nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String, nullable=True)
    last_job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    #: Structured-output request carried on every dispatched job
    #: (``migrations/versions/0164_sched_response_format.py``) — PG-only,
    #: the DuckDB sibling has no column for it (A3 ratchet, see
    #: ``src/repositories/agent_schedules.py``'s module docstring).
    response_format: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    timezone: Mapped[str | None] = mapped_column(String, nullable=True)
    home_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    config_revision: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=True
    )

    __table_args__ = (UniqueConstraint("agent_id", "name", name="uq_agent_schedules_agent_name"),)


class AgentScheduleProposal(Base):
    __tablename__ = "agent_schedule_proposals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    schedule: Mapped[str] = mapped_column(String, nullable=False)
    timezone: Mapped[str] = mapped_column(String, nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    schedule_id: Mapped[str | None] = mapped_column(String, nullable=True)
    action: Mapped[str] = mapped_column(String, server_default=text("'create'"), nullable=False)
    target_schedule_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expected_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    before: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    applied_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    applied_in_turn: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    tool_names: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    tool_grants: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    granted_keys: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    tool_apps: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'applied', 'declined', 'expired', 'superseded', 'undone')",
            name="ck_agent_schedule_proposals_status",
        ),
        CheckConstraint(
            "action IN ('create', 'update', 'pause', 'resume', 'delete')", name="ck_agent_schedule_proposals_action"
        ),
        Index("ix_agent_schedule_proposals_agent_owner", "agent_id", "owner_user_id", "status"),
    )


class AgentRun(Base):
    """One agent execution, whatever triggered it (``agent_runs``).

    PG-only under the A3 ratchet (``migrations/versions/0121_agent_runs.py``,
    no ``src/db.py`` ladder step, no DuckDB repository sibling) — wave 1 of
    ``docs/superpowers/specs/2026-09-09-agent-operations-surface-design.md``.

    Opened at DISPATCH rather than at completion, so a queued run is a
    visible run; closed by the worker at the one seam every terminal
    ``agent_response`` path already funnels through
    (``app/worker/runtime.py``). ``agent_schedules.last_status`` survives as
    a cache of the newest run for that schedule.

    Whether a run needs its owner is DERIVED
    (``src.agent_runs.needs_attention`` — ``status`` in
    ``ATTENTION_STATUSES`` and ``acknowledged_at IS NULL``), never stored:
    a boolean column would be a second source of truth for something these
    two already decide, and the pair would eventually disagree.

    Unlike its neighbours in this module this table carries indexes — see
    the migration's docstring for why the ``_v94_to_v95`` DuckDB ART-index
    note does not apply to a Postgres-only table.
    """

    __tablename__ = "agent_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    #: Whose authority the run held — distinct from ``triggered_by_user_id``
    #: (who caused it); a delegated run has a caller that is not the owner.
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    trigger_kind: Mapped[str] = mapped_column(String, nullable=False)
    #: Schedule id | inbound trigger id | delegating session id | None.
    trigger_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    triggered_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[str | None] = mapped_column(String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    home_session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    outcome_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    attention_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: The first tool call an unattended run had refused (0179) — what
    #: "Allow the tool it needed" pre-selects. Null for every other run.
    attention_tool: Mapped[str | None] = mapped_column(String, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String, nullable=True)
    stuck_dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stuck_dismissed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    tokens_input: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tokens_output: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tokens_cache_read: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    tokens_cache_creation: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    cancel_signalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_signal_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cancel_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completion_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    compactions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    report_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    headline: Mapped[str | None] = mapped_column(String, nullable=True)
    scrubbed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_agent_runs_agent_started", "agent_id", "started_at"),
        Index("ix_agent_runs_owner_status", "owner_user_id", "status"),
        # The activity surface's two reads (migration 0148): "how did this
        # schedule go last time" seeks on the equality pair with the ordering
        # already in the index, and "which conversations did nobody start" is
        # an IN over session_id. Without them both were sequential scans over
        # the one table in this feature with no natural ceiling.
        Index("ix_agent_runs_trigger", "trigger_kind", "trigger_ref", "started_at"),
        Index("ix_agent_runs_session", "session_id"),
        Index(
            "ix_agent_runs_cancel_unconfirmed",
            "cancel_signalled_at",
            postgresql_where=text("cancel_requested_at IS NOT NULL AND cancel_confirmed_at IS NULL"),
        ),
        Index(
            "ix_agent_runs_active_started",
            "started_at",
            postgresql_where=text("status IN ('queued', 'running') AND stuck_dismissed_at IS NULL"),
        ),
        CheckConstraint(
            "report_kind IS NULL OR report_kind IN ('none', 'findings', 'question', 'problem')",
            name="ck_agent_runs_report_kind",
        ),
    )
