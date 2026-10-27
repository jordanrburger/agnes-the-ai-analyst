"""Agentic workflows: definitions, activations, runs, approvals, receipts

Revision ID: 0403_agent_workflows
Revises: 0402_marketplace_manifest_dir
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0403_agent_workflows"
down_revision: str | Sequence[str] | None = "0402_marketplace_manifest_dir"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflows",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("authority_epoch", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paused_reason", sa.String(), nullable=True),
        sa.Column("schema_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("failure_streak_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "paused_reason IS NULL OR paused_reason IN ('trashed', 'ownership_transfer', 'owner_left', 'consent_revoked', 'failure_threshold', 'owner_request')",
            name="ck_workflows_paused_reason",
        ),
        sa.CheckConstraint("(paused_at IS NULL) = (paused_reason IS NULL)", name="ck_workflows_paused_pair"),
        sa.CheckConstraint("authority_epoch >= 0", name="ck_workflows_epoch"),
        sa.ForeignKeyConstraint(["artifact_id"], ["artifacts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("artifact_id"),
    )
    op.create_index("ix_workflows_owner", "workflows", ["owner_user_id"], unique=False)
    op.create_table(
        "workflow_consents",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("person_user_id", sa.String(), nullable=False),
        sa.Column("connection_ref", sa.String(), nullable=False),
        sa.Column(
            "scope", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("succession_allowed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "granted_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(), nullable=True),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["person_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_consents_person", "workflow_consents", ["person_user_id"], unique=False)
    op.create_index(
        "uq_workflow_consents_live",
        "workflow_consents",
        ["artifact_id", "person_user_id", "connection_ref"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "workflow_cursors",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), server_default=sa.text("'text'"), nullable=False),
        sa.Column("cursor_value", sa.String(), nullable=False),
        sa.Column("updated_by_run_id", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("kind IN ('text', 'number', 'timestamp')", name="ck_workflow_cursors_kind"),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "source", "scope"),
    )
    op.create_table(
        "workflow_deputies",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("deputy_user_id", sa.String(), nullable=False),
        sa.Column("granted_by", sa.String(), nullable=True),
        sa.Column(
            "granted_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["deputy_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "deputy_user_id"),
    )
    op.create_index("ix_workflow_deputies_user", "workflow_deputies", ["deputy_user_id"], unique=False)
    op.create_table(
        "workflow_deputy_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("deputy_user_id", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column(
            "detail", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("owner_notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_deputy_events_artifact", "workflow_deputy_events", ["artifact_id", "at"], unique=False)
    op.create_table(
        "workflow_event_keys",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("revision", sa.String(), server_default=sa.text("''"), nullable=False),
        sa.Column("first_run_id", sa.String(), nullable=True),
        sa.Column("last_run_id", sa.String(), nullable=True),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "source", "event_key"),
    )
    op.create_table(
        "workflow_event_revisions",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("event_key", sa.String(), nullable=False),
        sa.Column("revision", sa.String(), nullable=False),
        sa.Column("first_run_id", sa.String(), nullable=True),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("artifact_id", "source", "event_key", "revision"),
    )
    op.create_table(
        "workflow_versions",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "contract_fingerprints",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_by", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("digest ~ '^sha256:[0-9a-f]{64}$'", name="ck_workflow_versions_digest"),
        sa.ForeignKeyConstraint(
            ["artifact_id", "version_number"],
            ["artifact_versions.artifact_id", "artifact_versions.number"],
            name="fk_workflow_versions_artifact_version",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("artifact_id", "version_number"),
    )
    op.create_index("ix_workflow_versions_digest", "workflow_versions", ["digest"], unique=False)
    op.create_table(
        "workflow_activations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("definition_digest", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("activated_by", sa.String(), nullable=False),
        sa.Column("authority_epoch", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column(
            "pins", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "execution_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "acknowledgements",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "activated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("(state = 'active') = (retired_at IS NULL)", name="ck_workflow_activations_retired"),
        sa.CheckConstraint("state IN ('active', 'superseded', 'retired')", name="ck_workflow_activations_state"),
        sa.ForeignKeyConstraint(
            ["artifact_id", "version_number"],
            ["workflow_versions.artifact_id", "workflow_versions.version_number"],
            name="fk_workflow_activations_version",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["workflows.artifact_id"], name="fk_workflow_activations_workflow", ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_activations_digest", "workflow_activations", ["definition_digest"], unique=False)
    op.create_index(
        "ix_workflow_activations_version", "workflow_activations", ["artifact_id", "version_number"], unique=False
    )
    op.create_index(
        "uq_workflow_activations_active",
        "workflow_activations",
        ["artifact_id"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("parent_run_id", sa.String(), nullable=True),
        sa.Column("parent_invocation_key", sa.String(), nullable=True),
        sa.Column("seeded_from_run_id", sa.String(), nullable=True),
        sa.Column("depth", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("activation_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("initiator_user_id", sa.String(), nullable=True),
        sa.Column("mode", sa.String(), server_default=sa.text("'live'"), nullable=False),
        sa.Column("trigger_kind", sa.String(), nullable=False),
        sa.Column("trigger_key", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("authority_epoch", sa.Integer(), nullable=False),
        sa.Column("budget_cap_usd", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column("cancel_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("mode IN ('live', 'test')", name="ck_workflow_runs_mode"),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'waiting_for_approval', 'blocked', 'rejected', 'failed', 'cancelled', 'outcome_unknown', 'succeeded')",
            name="ck_workflow_runs_state",
        ),
        sa.CheckConstraint(
            "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun')", name="ck_workflow_runs_trigger_kind"
        ),
        sa.CheckConstraint(
            "(parent_run_id IS NULL) = (depth = 0) AND (parent_run_id IS NULL) = (id = root_run_id)",
            name="ck_workflow_runs_root_shape",
        ),
        sa.CheckConstraint("budget_cap_usd IS NULL OR budget_cap_usd > 0", name="ck_workflow_runs_budget"),
        sa.CheckConstraint("seeded_from_run_id IS NULL OR mode = 'test'", name="ck_workflow_runs_seeded_test"),
        sa.CheckConstraint("depth BETWEEN 0 AND 3", name="ck_workflow_runs_depth"),
        sa.ForeignKeyConstraint(["activation_id"], ["workflow_activations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["artifact_id"], ["workflows.artifact_id"], name="fk_workflow_runs_workflow", ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["parent_run_id"], ["workflow_runs.id"], name="fk_workflow_runs_parent", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["root_run_id"], ["workflow_runs.id"], name="fk_workflow_runs_root", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["seeded_from_run_id"], ["workflow_runs.id"], name="fk_workflow_runs_seeded_from", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_runs_artifact", "workflow_runs", ["artifact_id", "created_at"], unique=False)
    op.create_index("ix_workflow_runs_root", "workflow_runs", ["root_run_id"], unique=False)
    op.create_index("ix_workflow_runs_state", "workflow_runs", ["state"], unique=False)
    op.create_index(
        "uq_workflow_runs_child",
        "workflow_runs",
        ["parent_run_id", "parent_invocation_key"],
        unique=True,
        postgresql_where=sa.text("parent_run_id IS NOT NULL"),
    )
    op.create_index(
        "uq_workflow_runs_trigger",
        "workflow_runs",
        ["activation_id", "trigger_kind", "trigger_key"],
        unique=True,
        postgresql_where=sa.text("trigger_key IS NOT NULL AND parent_run_id IS NULL"),
    )
    op.create_table(
        "workflow_budget_reservations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("reserved_usd", sa.Numeric(precision=14, scale=6), nullable=False),
        sa.Column("actual_usd", sa.Numeric(precision=14, scale=6), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'reserved'"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('model_call', 'approver', 'child', 'step')", name="ck_workflow_budget_kind"),
        sa.CheckConstraint("state IN ('reserved', 'settled', 'unknown', 'released')", name="ck_workflow_budget_state"),
        sa.CheckConstraint("actual_usd IS NULL OR actual_usd >= 0", name="ck_workflow_budget_actual"),
        sa.CheckConstraint("reserved_usd >= 0", name="ck_workflow_budget_reserved"),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_budget_root", "workflow_budget_reservations", ["root_run_id", "state"], unique=False)
    op.create_table(
        "workflow_step_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("step_path", sa.String(), nullable=False),
        sa.Column("invocation_key", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("branch", sa.String(), server_default=sa.text("''"), nullable=False),
        sa.Column("iteration", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("decision", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("output_digest", sa.String(), nullable=True),
        sa.Column("agent_run_id", sa.String(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'running', 'waiting_for_approval', 'blocked', 'failed', 'skipped', 'succeeded')",
            name="ck_workflow_step_runs_state",
        ),
        sa.CheckConstraint("iteration >= 0", name="ck_workflow_step_runs_iteration"),
        sa.CheckConstraint("max_attempts BETWEEN 1 AND 3 AND attempts >= 0", name="ck_workflow_step_runs_attempts"),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("run_id", "invocation_key", name="uq_workflow_step_runs_invocation"),
        sa.UniqueConstraint("run_id", "step_path", "branch", "iteration", name="uq_workflow_step_runs_identity"),
    )
    op.create_index(
        "ix_workflow_step_runs_deadline",
        "workflow_step_runs",
        ["deadline_at"],
        unique=False,
        postgresql_where=sa.text("deadline_at IS NOT NULL"),
    )
    op.create_index("ix_workflow_step_runs_run", "workflow_step_runs", ["run_id"], unique=False)
    op.create_table(
        "workflow_invocations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("invocation_key", sa.String(), nullable=False),
        sa.Column("step_run_id", sa.String(), nullable=True),
        sa.Column("contract_name", sa.String(), nullable=False),
        sa.Column("effect", sa.String(), nullable=False),
        sa.Column("retry", sa.String(), nullable=False),
        sa.Column("payload_hash", sa.String(), nullable=False),
        sa.Column("destination_digest", sa.String(), nullable=False),
        sa.Column("credential_subject_user_id", sa.String(), nullable=True),
        sa.Column("consent_id", sa.String(), nullable=True),
        sa.Column("business_event_key", sa.String(), nullable=True),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("approvals_required", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("evidence_digest", sa.String(), nullable=True),
        sa.Column("policy_digest", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'planned'"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("effect = 'read' OR retry <> 'safe'", name="ck_workflow_invocations_write_retry"),
        sa.CheckConstraint("effect IN ('read', 'write')", name="ck_workflow_invocations_effect"),
        sa.CheckConstraint("retry IN ('safe', 'keyed', 'once')", name="ck_workflow_invocations_retry"),
        sa.CheckConstraint(
            "state IN ('planned', 'claimed', 'sent', 'succeeded', 'failed', 'outcome_unknown', 'cancelled')",
            name="ck_workflow_invocations_state",
        ),
        sa.CheckConstraint("max_attempts >= 1", name="ck_workflow_invocations_attempts"),
        sa.CheckConstraint("approvals_required BETWEEN 0 AND 3", name="ck_workflow_invocations_approvals"),
        sa.CheckConstraint(
            "approvals_required = 0 OR (evidence_digest IS NOT NULL AND policy_digest IS NOT NULL)",
            name="ck_workflow_invocations_approval_digests",
        ),
        sa.CheckConstraint("retry <> 'once' OR max_attempts = 1", name="ck_workflow_invocations_once"),
        sa.ForeignKeyConstraint(["consent_id"], ["workflow_consents.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_run_id"], ["workflow_step_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("root_run_id", "invocation_key", name="uq_workflow_invocations_key"),
    )
    op.create_index("ix_workflow_invocations_run", "workflow_invocations", ["run_id"], unique=False)
    op.create_index("ix_workflow_invocations_state", "workflow_invocations", ["state"], unique=False)
    op.create_table(
        "workflow_approvals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("policy", sa.String(), nullable=False),
        sa.Column("stage", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("payload_hash", sa.String(), nullable=False),
        sa.Column("evidence_digest", sa.String(), nullable=False),
        sa.Column("policy_digest", sa.String(), nullable=False),
        sa.Column("authority_epoch", sa.Integer(), nullable=False),
        sa.Column("assignee_user_id", sa.String(), nullable=True),
        sa.Column("owner_routed", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("approver_agent_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by_user_id", sa.String(), nullable=True),
        sa.Column("decided_via", sa.String(), nullable=True),
        sa.Column("approver_agent_run_id", sa.String(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_by_attempt_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("(state = 'consumed') = (consumed_at IS NOT NULL)", name="ck_workflow_approvals_consumed"),
        sa.CheckConstraint(
            "decided_via IS NULL OR decided_via IN ('person', 'agent')", name="ck_workflow_approvals_decided_via"
        ),
        sa.CheckConstraint("policy IN ('agent', 'person')", name="ck_workflow_approvals_policy"),
        sa.CheckConstraint(
            "state IN ('pending', 'approved', 'denied', 'expired', 'cancelled', 'consumed')",
            name="ck_workflow_approvals_state",
        ),
        sa.CheckConstraint("stage >= 1", name="ck_workflow_approvals_stage"),
        sa.ForeignKeyConstraint(["invocation_id"], ["workflow_invocations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_workflow_approvals_assignee", "workflow_approvals", ["assignee_user_id", "state"], unique=False)
    op.create_index(
        "ix_workflow_approvals_expiry",
        "workflow_approvals",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "uq_workflow_approvals_open",
        "workflow_approvals",
        ["invocation_id", "stage"],
        unique=True,
        postgresql_where=sa.text("state IN ('pending', 'approved', 'consumed')"),
    )
    op.create_table(
        "workflow_attempts",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("authority_epoch", sa.Integer(), nullable=False),
        sa.Column("approval_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'claimed'"), nullable=False),
        sa.Column("worker", sa.String(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "claimed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('claimed', 'sent', 'accepted', 'rejected', 'unknown')", name="ck_workflow_attempts_state"
        ),
        sa.CheckConstraint("attempt_no >= 1", name="ck_workflow_attempts_number"),
        sa.ForeignKeyConstraint(["approval_id"], ["workflow_approvals.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["invocation_id"], ["workflow_invocations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("invocation_id", "attempt_no", name="uq_workflow_attempts_number"),
    )
    op.create_table(
        "workflow_receipts",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("invocation_id", sa.String(), nullable=False),
        sa.Column("attempt_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("provider_ref", sa.String(), nullable=True),
        sa.Column("response_digest", sa.String(), nullable=True),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "state IN ('sent', 'accepted', 'rejected', 'unknown', 'reconciled_accepted', 'reconciled_not_sent')",
            name="ck_workflow_receipts_state",
        ),
        sa.ForeignKeyConstraint(["attempt_id"], ["workflow_attempts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invocation_id"], ["workflow_invocations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("attempt_id"),
    )
    op.create_index("ix_workflow_receipts_invocation", "workflow_receipts", ["invocation_id"], unique=False)
    op.create_table(
        "workflow_receipt_events",
        sa.Column("receipt_id", sa.String(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("from_state", sa.String(), nullable=True),
        sa.Column("to_state", sa.String(), nullable=False),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint(
            "to_state IN ('sent', 'accepted', 'rejected', 'unknown', 'reconciled_accepted', 'reconciled_not_sent')",
            name="ck_workflow_receipt_events_state",
        ),
        sa.ForeignKeyConstraint(["receipt_id"], ["workflow_receipts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("receipt_id", "seq"),
    )
    op.create_table(
        "workflow_watch_items",
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "outcome IN ('failed', 'blocked', 'outcome_unknown')", name="ck_workflow_watch_items_outcome"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_workflow_watch_items_artifact", "workflow_watch_items", ["artifact_id"], unique=False)
    op.create_index(
        "ix_workflow_watch_items_open",
        "workflow_watch_items",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("handled_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_workflow_watch_items_open", table_name="workflow_watch_items", postgresql_where=sa.text("handled_at IS NULL")
    )
    op.drop_index("ix_workflow_watch_items_artifact", table_name="workflow_watch_items")
    op.drop_table("workflow_watch_items")
    op.drop_table("workflow_receipt_events")
    op.drop_index("ix_workflow_receipts_invocation", table_name="workflow_receipts")
    op.drop_table("workflow_receipts")
    op.drop_table("workflow_attempts")
    op.drop_index(
        "uq_workflow_approvals_open",
        table_name="workflow_approvals",
        postgresql_where=sa.text("state IN ('pending', 'approved', 'consumed')"),
    )
    op.drop_index(
        "ix_workflow_approvals_expiry", table_name="workflow_approvals", postgresql_where=sa.text("state = 'pending'")
    )
    op.drop_index("ix_workflow_approvals_assignee", table_name="workflow_approvals")
    op.drop_table("workflow_approvals")
    op.drop_index("ix_workflow_invocations_state", table_name="workflow_invocations")
    op.drop_index("ix_workflow_invocations_run", table_name="workflow_invocations")
    op.drop_table("workflow_invocations")
    op.drop_index("ix_workflow_step_runs_run", table_name="workflow_step_runs")
    op.drop_index(
        "ix_workflow_step_runs_deadline",
        table_name="workflow_step_runs",
        postgresql_where=sa.text("deadline_at IS NOT NULL"),
    )
    op.drop_table("workflow_step_runs")
    op.drop_index("ix_workflow_budget_root", table_name="workflow_budget_reservations")
    op.drop_table("workflow_budget_reservations")
    op.drop_index(
        "uq_workflow_runs_trigger",
        table_name="workflow_runs",
        postgresql_where=sa.text("trigger_key IS NOT NULL AND parent_run_id IS NULL"),
    )
    op.drop_index(
        "uq_workflow_runs_child", table_name="workflow_runs", postgresql_where=sa.text("parent_run_id IS NOT NULL")
    )
    op.drop_index("ix_workflow_runs_state", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_root", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_artifact", table_name="workflow_runs")
    op.drop_table("workflow_runs")
    op.drop_index(
        "uq_workflow_activations_active",
        table_name="workflow_activations",
        postgresql_where=sa.text("state = 'active'"),
    )
    op.drop_index("ix_workflow_activations_version", table_name="workflow_activations")
    op.drop_index("ix_workflow_activations_digest", table_name="workflow_activations")
    op.drop_table("workflow_activations")
    op.drop_index("ix_workflow_versions_digest", table_name="workflow_versions")
    op.drop_table("workflow_versions")
    op.drop_table("workflow_event_revisions")
    op.drop_table("workflow_event_keys")
    op.drop_index("ix_workflow_deputies_user", table_name="workflow_deputies")
    op.drop_index("ix_workflow_deputy_events_artifact", table_name="workflow_deputy_events")
    op.drop_table("workflow_deputy_events")
    op.drop_table("workflow_deputies")
    op.drop_table("workflow_cursors")
    op.drop_index(
        "uq_workflow_consents_live", table_name="workflow_consents", postgresql_where=sa.text("revoked_at IS NULL")
    )
    op.drop_index("ix_workflow_consents_person", table_name="workflow_consents")
    op.drop_table("workflow_consents")
    op.drop_index("ix_workflows_owner", table_name="workflows")
    op.drop_table("workflows")
