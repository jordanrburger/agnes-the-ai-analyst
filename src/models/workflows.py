from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

PAUSE_REASONS: tuple[str, ...] = (
    "trashed",
    "ownership_transfer",
    "owner_left",
    "consent_revoked",
    "failure_threshold",
    "owner_request",
)
WATCH_OUTCOMES: tuple[str, ...] = ("failed", "blocked", "outcome_unknown")
ACTIVATION_STATES: tuple[str, ...] = ("active", "superseded", "retired", "test")
RUN_STATES: tuple[str, ...] = (
    "queued",
    "running",
    "waiting_for_approval",
    "blocked",
    "rejected",
    "failed",
    "cancelled",
    "outcome_unknown",
    "succeeded",
)
RUN_TERMINAL_STATES: tuple[str, ...] = ("rejected", "failed", "cancelled", "succeeded")
RUN_MODES: tuple[str, ...] = ("live", "test")
TRIGGER_KINDS: tuple[str, ...] = ("manual", "schedule", "nested", "rerun", "webhook", "form", "replay")
STEP_STATES: tuple[str, ...] = (
    "pending",
    "running",
    "waiting_for_approval",
    "blocked",
    "failed",
    "skipped",
    "succeeded",
)
INVOCATION_STATES: tuple[str, ...] = (
    "planned",
    "claimed",
    "sent",
    "succeeded",
    "failed",
    "outcome_unknown",
    "cancelled",
)
ATTEMPT_STATES: tuple[str, ...] = ("claimed", "sent", "accepted", "rejected", "unknown", "not_sent")
RECEIPT_STATES: tuple[str, ...] = (
    "sent",
    "accepted",
    "rejected",
    "unknown",
    "reconciled_accepted",
    "reconciled_not_sent",
)
APPROVAL_POLICIES: tuple[str, ...] = ("agent", "person")
APPROVAL_STATES: tuple[str, ...] = (
    "pending",
    "approved",
    "denied",
    "expired",
    "cancelled",
    "consumed",
    "escalated",
)
HUMAN_TASK_STATES: tuple[str, ...] = ("open", "answered", "expired", "cancelled", "delivered")
RESERVATION_KINDS: tuple[str, ...] = ("model_call", "approver", "child", "step", "phone_call")
RESERVATION_STATES: tuple[str, ...] = ("reserved", "settled", "unknown", "released")
RETRY_CLASSES: tuple[str, ...] = ("safe", "keyed", "once")
EFFECT_CLASSES: tuple[str, ...] = ("read", "write")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class Workflow(Base):
    __tablename__ = "workflows"

    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True)
    owner_user_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paused_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    failure_streak_reset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("authority_epoch >= 0", name="ck_workflows_epoch"),
        CheckConstraint(
            f"paused_reason IS NULL OR {_in('paused_reason', PAUSE_REASONS)}",
            name="ck_workflows_paused_reason",
        ),
        CheckConstraint("(paused_at IS NULL) = (paused_reason IS NULL)", name="ck_workflows_paused_pair"),
        Index("ix_workflows_owner", "owner_user_id"),
        Index("ix_workflows_recent", text("updated_at DESC"), text("artifact_id DESC")),
    )


class WorkflowVersion(Base):
    __tablename__ = "workflow_versions"

    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    version_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    definition: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    digest: Mapped[str] = mapped_column(String, nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    contract_fingerprints: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    restored_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "version_number"],
            ["artifact_versions.artifact_id", "artifact_versions.number"],
            ondelete="CASCADE",
            name="fk_workflow_versions_artifact_version",
        ),
        CheckConstraint("digest ~ '^sha256:[0-9a-f]{64}$'", name="ck_workflow_versions_digest"),
        Index("ix_workflow_versions_digest", "digest"),
    )


class WorkflowActivation(Base):
    __tablename__ = "workflow_activations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    definition_digest: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    activated_by: Mapped[str] = mapped_column(String, nullable=False)
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    pins: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    execution_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    acknowledgements: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    activated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    skipped_slot_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    skipped_slot_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    skipped_slots: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    __table_args__ = (
        ForeignKeyConstraint(
            ["artifact_id", "version_number"],
            ["workflow_versions.artifact_id", "workflow_versions.version_number"],
            ondelete="RESTRICT",
            name="fk_workflow_activations_version",
        ),
        ForeignKeyConstraint(
            ["artifact_id"], ["workflows.artifact_id"], ondelete="RESTRICT", name="fk_workflow_activations_workflow"
        ),
        CheckConstraint(_in("state", ACTIVATION_STATES), name="ck_workflow_activations_state"),
        CheckConstraint("char_length(note) <= 500", name="ck_workflow_activations_note_length"),
        CheckConstraint("(state IN ('active', 'test')) = (retired_at IS NULL)", name="ck_workflow_activations_retired"),
        Index(
            "uq_workflow_activations_active",
            "artifact_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
        Index("ix_workflow_activations_version", "artifact_id", "version_number"),
        Index("ix_workflow_activations_digest", "definition_digest"),
    )


class WorkflowConsent(Base):
    __tablename__ = "workflow_consents"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"))
    person_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    connection_ref: Mapped[str] = mapped_column(String, nullable=False)
    scope: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    succession_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index(
            "uq_workflow_consents_live",
            "artifact_id",
            "person_user_id",
            "connection_ref",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
        Index("ix_workflow_consents_person", "person_user_id"),
    )


class WorkflowDeputy(Base):
    __tablename__ = "workflow_deputies"

    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    deputy_user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    granted_by: Mapped[str | None] = mapped_column(String, nullable=True)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (Index("ix_workflow_deputies_user", "deputy_user_id"),)


class WorkflowDeputyEvent(Base):
    __tablename__ = "workflow_deputy_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    artifact_id: Mapped[str] = mapped_column(String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"))
    deputy_user_id: Mapped[str] = mapped_column(String, nullable=False)
    action: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    owner_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (Index("ix_workflow_deputy_events_artifact", "artifact_id", "at"),)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    root_run_id: Mapped[str] = mapped_column(String, nullable=False)
    parent_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    parent_invocation_key: Mapped[str | None] = mapped_column(String, nullable=True)
    seeded_from_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    replayed_from_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    replay_context: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    rerun_of_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    depth: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    activation_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_activations.id", ondelete="RESTRICT"), nullable=False
    )
    owner_user_id: Mapped[str] = mapped_column(String, nullable=False)
    initiator_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    mode: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'live'"))
    trigger_kind: Mapped[str] = mapped_column(String, nullable=False)
    trigger_key: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'queued'"))
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    budget_cap_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    blocked_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    blocked_code: Mapped[str | None] = mapped_column(String, nullable=True)
    tick_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    lost_ticks: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    previous_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    previous_success_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))

    __table_args__ = (
        ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE", name="fk_workflow_runs_root"),
        ForeignKeyConstraint(
            ["parent_run_id"], ["workflow_runs.id"], ondelete="CASCADE", name="fk_workflow_runs_parent"
        ),
        ForeignKeyConstraint(
            ["artifact_id"], ["workflows.artifact_id"], ondelete="RESTRICT", name="fk_workflow_runs_workflow"
        ),
        ForeignKeyConstraint(
            ["seeded_from_run_id"], ["workflow_runs.id"], ondelete="SET NULL", name="fk_workflow_runs_seeded_from"
        ),
        ForeignKeyConstraint(
            ["replayed_from_run_id"],
            ["workflow_runs.id"],
            ondelete="SET NULL",
            name="fk_workflow_runs_replayed_from",
        ),
        ForeignKeyConstraint(
            ["rerun_of_run_id"], ["workflow_runs.id"], ondelete="SET NULL", name="fk_workflow_runs_rerun_of"
        ),
        Index(
            "uq_workflow_runs_child",
            "parent_run_id",
            "parent_invocation_key",
            unique=True,
            postgresql_where=text("parent_run_id IS NOT NULL"),
        ),
        CheckConstraint(_in("state", RUN_STATES), name="ck_workflow_runs_state"),
        CheckConstraint(_in("mode", RUN_MODES), name="ck_workflow_runs_mode"),
        CheckConstraint(_in("trigger_kind", TRIGGER_KINDS), name="ck_workflow_runs_trigger_kind"),
        CheckConstraint("depth BETWEEN 0 AND 3", name="ck_workflow_runs_depth"),
        CheckConstraint(
            "(parent_run_id IS NULL) = (depth = 0) AND (parent_run_id IS NULL) = (id = root_run_id)",
            name="ck_workflow_runs_root_shape",
        ),
        CheckConstraint("budget_cap_usd IS NULL OR budget_cap_usd > 0", name="ck_workflow_runs_budget"),
        CheckConstraint("seeded_from_run_id IS NULL OR mode = 'test'", name="ck_workflow_runs_seeded_test"),
        CheckConstraint("replayed_from_run_id IS NULL OR mode = 'test'", name="ck_workflow_runs_replayed_test"),
        CheckConstraint("replay_context IS NULL OR mode = 'test'", name="ck_workflow_runs_replay_context_test"),
        CheckConstraint(
            "rerun_of_run_id IS NULL OR (mode = 'live' AND trigger_kind = 'rerun' AND parent_run_id IS NULL)",
            name="ck_workflow_runs_rerun_live",
        ),
        Index(
            "uq_workflow_runs_rerun_of",
            "rerun_of_run_id",
            unique=True,
            postgresql_where=text("rerun_of_run_id IS NOT NULL"),
        ),
        Index(
            "uq_workflow_runs_trigger",
            "activation_id",
            "trigger_kind",
            "trigger_key",
            unique=True,
            postgresql_where=text("trigger_key IS NOT NULL AND parent_run_id IS NULL"),
        ),
        Index("ix_workflow_runs_artifact", "artifact_id", "created_at"),
        Index("ix_workflow_runs_root", "root_run_id"),
        Index("ix_workflow_runs_state", "state"),
        Index(
            "ix_workflow_runs_seeded_from",
            "seeded_from_run_id",
            postgresql_where=text("seeded_from_run_id IS NOT NULL"),
        ),
        Index(
            "ix_workflow_runs_replayed_from",
            "replayed_from_run_id",
            postgresql_where=text("replayed_from_run_id IS NOT NULL"),
        ),
        Index(
            "ix_workflow_runs_live_finished",
            "artifact_id",
            text("finished_at DESC"),
            postgresql_where=text("parent_run_id IS NULL AND mode = 'live'"),
        ),
    )


class WorkflowRunHistory(Base):
    __tablename__ = "workflow_run_history"

    artifact_id: Mapped[str] = mapped_column(String, primary_key=True)
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_succeeded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowStepRun(Base):
    __tablename__ = "workflow_step_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    step_path: Mapped[str] = mapped_column(String, nullable=False)
    invocation_key: Mapped[str] = mapped_column(String, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    branch: Mapped[str] = mapped_column(String, nullable=False, server_default=text("''"))
    iteration: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    decision: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    output: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    output_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("run_id", "step_path", "branch", "iteration", name="uq_workflow_step_runs_identity"),
        UniqueConstraint("run_id", "invocation_key", name="uq_workflow_step_runs_invocation"),
        CheckConstraint("max_attempts BETWEEN 1 AND 3 AND attempts >= 0", name="ck_workflow_step_runs_attempts"),
        CheckConstraint(_in("state", STEP_STATES), name="ck_workflow_step_runs_state"),
        CheckConstraint("iteration >= 0", name="ck_workflow_step_runs_iteration"),
        Index("ix_workflow_step_runs_run", "run_id"),
        Index("ix_workflow_step_runs_deadline", "deadline_at", postgresql_where=text("deadline_at IS NOT NULL")),
    )


class WorkflowInvocation(Base):
    __tablename__ = "workflow_invocations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    root_run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    invocation_key: Mapped[str] = mapped_column(String, nullable=False)
    step_run_id: Mapped[str | None] = mapped_column(String, ForeignKey("workflow_step_runs.id", ondelete="SET NULL"))
    contract_name: Mapped[str] = mapped_column(String, nullable=False)
    effect: Mapped[str] = mapped_column(String, nullable=False)
    retry: Mapped[str] = mapped_column(String, nullable=False)
    payload_hash: Mapped[str] = mapped_column(String, nullable=False)
    destination_digest: Mapped[str] = mapped_column(String, nullable=False)
    credential_subject_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    consent_id: Mapped[str | None] = mapped_column(String, ForeignKey("workflow_consents.id", ondelete="SET NULL"))
    business_event_key: Mapped[str | None] = mapped_column(String, nullable=True)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    approvals_required: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    evidence_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    policy_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'planned'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        UniqueConstraint("root_run_id", "invocation_key", name="uq_workflow_invocations_key"),
        CheckConstraint(_in("state", INVOCATION_STATES), name="ck_workflow_invocations_state"),
        CheckConstraint(_in("effect", EFFECT_CLASSES), name="ck_workflow_invocations_effect"),
        CheckConstraint(_in("retry", RETRY_CLASSES), name="ck_workflow_invocations_retry"),
        CheckConstraint("max_attempts >= 1", name="ck_workflow_invocations_attempts"),
        CheckConstraint("approvals_required BETWEEN 0 AND 3", name="ck_workflow_invocations_approvals"),
        CheckConstraint(
            "approvals_required = 0 OR (evidence_digest IS NOT NULL AND policy_digest IS NOT NULL)",
            name="ck_workflow_invocations_approval_digests",
        ),
        CheckConstraint("retry <> 'once' OR max_attempts = 1", name="ck_workflow_invocations_once"),
        CheckConstraint("effect = 'read' OR retry <> 'safe'", name="ck_workflow_invocations_write_retry"),
        Index("ix_workflow_invocations_run", "run_id"),
        Index("ix_workflow_invocations_state", "state"),
        Index(
            "ix_workflow_invocations_step_run",
            "step_run_id",
            postgresql_where=text("step_run_id IS NOT NULL"),
        ),
    )


class WorkflowAttempt(Base):
    __tablename__ = "workflow_attempts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    invocation_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_invocations.id", ondelete="CASCADE"), nullable=False
    )
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    approval_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("workflow_approvals.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'claimed'"))
    worker: Mapped[str | None] = mapped_column(String, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    claimed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        UniqueConstraint("invocation_id", "attempt_no", name="uq_workflow_attempts_number"),
        CheckConstraint(_in("state", ATTEMPT_STATES), name="ck_workflow_attempts_state"),
        CheckConstraint("attempt_no >= 1", name="ck_workflow_attempts_number"),
    )


class WorkflowReceipt(Base):
    __tablename__ = "workflow_receipts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    invocation_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_invocations.id", ondelete="CASCADE"), nullable=False
    )
    attempt_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_attempts.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    state: Mapped[str] = mapped_column(String, nullable=False)
    provider_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    response_digest: Mapped[str | None] = mapped_column(String, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(_in("state", RECEIPT_STATES), name="ck_workflow_receipts_state"),
        Index("ix_workflow_receipts_invocation", "invocation_id"),
    )


class WorkflowReceiptEvent(Base):
    __tablename__ = "workflow_receipt_events"

    receipt_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_receipts.id", ondelete="CASCADE"), primary_key=True
    )
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    from_state: Mapped[str | None] = mapped_column(String, nullable=True)
    to_state: Mapped[str] = mapped_column(String, nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (CheckConstraint(_in("to_state", RECEIPT_STATES), name="ck_workflow_receipt_events_state"),)


class WorkflowApproval(Base):
    __tablename__ = "workflow_approvals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    root_run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    invocation_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_invocations.id", ondelete="CASCADE"), nullable=False
    )
    policy: Mapped[str] = mapped_column(String, nullable=False)
    stage: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    payload_hash: Mapped[str] = mapped_column(String, nullable=False)
    evidence_digest: Mapped[str] = mapped_column(String, nullable=False)
    policy_digest: Mapped[str] = mapped_column(String, nullable=False)
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    assignee_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_routed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    approver_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    decided_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_via: Mapped[str | None] = mapped_column(String, nullable=True)
    approver_agent_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_by_attempt_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision_code: Mapped[str | None] = mapped_column(String, nullable=True)
    escalated_from: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint(_in("policy", APPROVAL_POLICIES), name="ck_workflow_approvals_policy"),
        CheckConstraint(_in("state", APPROVAL_STATES), name="ck_workflow_approvals_state"),
        CheckConstraint("stage >= 1", name="ck_workflow_approvals_stage"),
        CheckConstraint(
            "decided_via IS NULL OR decided_via IN ('person', 'agent')", name="ck_workflow_approvals_decided_via"
        ),
        CheckConstraint("(state = 'consumed') = (consumed_at IS NOT NULL)", name="ck_workflow_approvals_consumed"),
        Index(
            "uq_workflow_approvals_open",
            "invocation_id",
            "stage",
            unique=True,
            postgresql_where=text("state IN ('pending', 'approved', 'consumed')"),
        ),
        Index(
            "uq_workflow_approvals_escalated_from",
            "escalated_from",
            unique=True,
            postgresql_where=text("escalated_from IS NOT NULL"),
        ),
        Index("ix_workflow_approvals_assignee", "assignee_user_id", "state"),
        Index("ix_workflow_approvals_expiry", "expires_at", postgresql_where=text("state = 'pending'")),
        Index("ix_workflow_approvals_root", "root_run_id"),
    )


class WorkflowHumanTask(Base):
    __tablename__ = "workflow_human_tasks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    root_run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    step_run_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_step_runs.id", ondelete="CASCADE"), nullable=False
    )
    step_name: Mapped[str] = mapped_column(String, nullable=False)
    assignee_user_id: Mapped[str] = mapped_column(String, nullable=False)
    authority_epoch: Mapped[int] = mapped_column(Integer, nullable=False)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    task_parts: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB, nullable=True)
    output_schema: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    schema_digest: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'open'"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    answer: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    answered_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_fingerprint: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    escalate_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    escalated_to_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    escalation_mode: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint(_in("state", HUMAN_TASK_STATES), name="ck_workflow_human_tasks_state"),
        CheckConstraint("(state = 'answered') = (answered_at IS NOT NULL)", name="ck_workflow_human_tasks_answered"),
        CheckConstraint(
            "escalation_mode IS NULL OR escalation_mode IN ('add', 'hand_over')",
            name="ck_workflow_human_tasks_escalation_mode",
        ),
        UniqueConstraint("step_run_id", name="uq_workflow_human_tasks_step"),
        Index("ix_workflow_human_tasks_assignee", "assignee_user_id", "state"),
        Index("ix_workflow_human_tasks_root", "root_run_id", "state"),
        Index("ix_workflow_human_tasks_expiry", "expires_at", postgresql_where=text("state = 'open'")),
        Index(
            "ix_workflow_human_tasks_escalated_to",
            "escalated_to_user_id",
            postgresql_where=text("state = 'open' AND escalated_to_user_id IS NOT NULL"),
        ),
    )


class WorkflowBudgetReservation(Base):
    __tablename__ = "workflow_budget_reservations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    root_run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    run_id: Mapped[str] = mapped_column(String, nullable=False)
    invocation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(14, 6), nullable=False)
    actual_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6), nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'reserved'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(_in("kind", RESERVATION_KINDS), name="ck_workflow_budget_kind"),
        CheckConstraint(_in("state", RESERVATION_STATES), name="ck_workflow_budget_state"),
        CheckConstraint("reserved_usd >= 0", name="ck_workflow_budget_reserved"),
        CheckConstraint("actual_usd IS NULL OR actual_usd >= 0", name="ck_workflow_budget_actual"),
        Index("ix_workflow_budget_root", "root_run_id", "state"),
    )


class WorkflowEventKey(Base):
    __tablename__ = "workflow_event_keys"

    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String, primary_key=True)
    event_key: Mapped[str] = mapped_column(String, primary_key=True)
    revision: Mapped[str] = mapped_column(String, nullable=False, server_default=text("''"))
    first_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    last_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class WorkflowEventRevision(Base):
    __tablename__ = "workflow_event_revisions"

    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String, primary_key=True)
    event_key: Mapped[str] = mapped_column(String, primary_key=True)
    revision: Mapped[str] = mapped_column(String, primary_key=True)
    first_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowCursor(Base):
    __tablename__ = "workflow_cursors"

    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    source: Mapped[str] = mapped_column(String, primary_key=True)
    scope: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'text'"))
    cursor_value: Mapped[str] = mapped_column(String, nullable=False)
    updated_by_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (CheckConstraint("kind IN ('text', 'number', 'timestamp')", name="ck_workflow_cursors_kind"),)


class WorkflowWatchItem(Base):
    __tablename__ = "workflow_watch_items"

    run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True)
    artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), nullable=False
    )
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    batch_key: Mapped[str | None] = mapped_column(String, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    seen_error: Mapped[str] = mapped_column(String, nullable=False, server_default="")
    generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")

    __table_args__ = (
        CheckConstraint(_in("outcome", WATCH_OUTCOMES), name="ck_workflow_watch_items_outcome"),
        Index("ix_workflow_watch_items_artifact", "artifact_id"),
        Index("ix_workflow_watch_items_open", "created_at", postgresql_where=text("handled_at IS NULL")),
    )


class WorkflowEventWebhook(Base):
    __tablename__ = "workflow_event_webhooks"

    workflow_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    consecutive_failures: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class WorkflowEventOutbox(Base):
    __tablename__ = "workflow_event_outbox"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    event_id: Mapped[str] = mapped_column(String, nullable=False)
    workflow_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_event_webhooks.workflow_artifact_id", ondelete="CASCADE"), nullable=False
    )
    root_run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'queued'"))
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    last_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("state IN ('queued', 'delivered', 'dead', 'dropped')", name="ck_workflow_event_outbox_state"),
        CheckConstraint(
            "type IN ('workflow_run.started', 'workflow_run.waiting', 'workflow_run.finished')",
            name="ck_workflow_event_outbox_type",
        ),
        UniqueConstraint("event_id", name="uq_workflow_event_outbox_event"),
        UniqueConstraint("root_run_id", "sequence", name="uq_workflow_event_outbox_sequence"),
        Index("ix_workflow_event_outbox_due", "next_attempt_at", postgresql_where=text("state = 'queued'")),
        Index("ix_workflow_event_outbox_artifact", "workflow_artifact_id", "state"),
    )


class WorkflowRunEventSequence(Base):
    __tablename__ = "workflow_run_event_sequences"

    root_run_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True
    )
    last_sequence: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))


class WorkflowTrigger(Base):
    __tablename__ = "workflow_triggers"

    workflow_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'agnes'"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    armed_by: Mapped[str] = mapped_column(String, nullable=False)
    armed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    rate_limit_per_hour: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("60"))
    max_concurrent_runs: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("3"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )

    __table_args__ = (
        CheckConstraint("provider IN ('agnes', 'github', 'linear', 'jira')", name="ck_workflow_triggers_provider"),
        CheckConstraint("rate_limit_per_hour BETWEEN 1 AND 10000", name="ck_workflow_triggers_rate"),
        CheckConstraint("max_concurrent_runs BETWEEN 1 AND 50", name="ck_workflow_triggers_concurrency"),
    )


class WorkflowJobGrant(Base):
    __tablename__ = "workflow_job_grants"

    workflow_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), primary_key=True
    )
    app_id: Mapped[str] = mapped_column(String, ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False)
    job_name: Mapped[str] = mapped_column(String, nullable=False)
    service_account_id: Mapped[str] = mapped_column(String, nullable=False)
    granted_by: Mapped[str] = mapped_column(String, nullable=False)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class WorkflowJobLink(Base):
    __tablename__ = "workflow_job_links"
    __table_args__ = (UniqueConstraint("job_run_id", name="uq_workflow_job_links_job_run"),)

    root_run_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True
    )
    invocation_key: Mapped[str] = mapped_column(String, primary_key=True)
    job_run_id: Mapped[str] = mapped_column(String, nullable=False)
    artifact_id: Mapped[str] = mapped_column(String, nullable=False)
    app_id: Mapped[str] = mapped_column(String, nullable=False)
    app_slug: Mapped[str] = mapped_column(String, nullable=False)
    job_name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class WorkflowTriggerDelivery(Base):
    __tablename__ = "workflow_trigger_deliveries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    workflow_artifact_id: Mapped[str] = mapped_column(
        String, ForeignKey("workflows.artifact_id", ondelete="CASCADE"), nullable=False
    )
    dedupe_key: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome: Mapped[str] = mapped_column(String, nullable=False)
    run_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("workflow_runs.id", ondelete="SET NULL"), nullable=True
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "outcome IN ('accepted', 'ignored', 'duplicate', 'rate_limited', 'rejected')",
            name="ck_workflow_trigger_deliveries_outcome",
        ),
        UniqueConstraint("workflow_artifact_id", "dedupe_key", name="uq_workflow_trigger_deliveries_key"),
        Index("ix_workflow_trigger_deliveries_window", "workflow_artifact_id", "received_at"),
    )


class WorkflowRunInput(Base):
    __tablename__ = "workflow_run_inputs"

    run_id: Mapped[str] = mapped_column(String, ForeignKey("workflow_runs.id", ondelete="CASCADE"), primary_key=True)
    input: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
