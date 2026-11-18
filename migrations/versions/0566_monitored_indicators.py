from __future__ import annotations

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0566_monitored_indicators"
down_revision = "0565_access_policy_writers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "monitoring_sets",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column(
            "group_ids", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column(
            "context", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "cadence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("config_revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("next_due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("current_evaluation_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "jsonb_typeof(group_ids) = 'array' AND ((scope = 'personal' AND jsonb_array_length(group_ids) = 0) OR (scope = 'shared' AND jsonb_array_length(group_ids) > 0))",
            name="ck_monitoring_sets_audience",
        ),
        sa.CheckConstraint("scope IN ('personal', 'shared')", name="ck_monitoring_sets_scope"),
        sa.CheckConstraint("config_revision > 0", name="ck_monitoring_sets_revision"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_monitoring_sets_due", "monitoring_sets", ["next_due_at"], unique=False, postgresql_where=sa.text("enabled")
    )
    op.create_index("ix_monitoring_sets_owner", "monitoring_sets", ["owner_user_id"], unique=False)
    op.create_table(
        "monitoring_indicators",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("set_id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("source", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("config_revision", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["set_id"], ["monitoring_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_monitoring_indicators_set", "monitoring_indicators", ["set_id", "position"], unique=False)
    op.create_table(
        "monitoring_selections",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("set_id", sa.String(), nullable=True),
        sa.Column("indicator_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("num_nonnulls(set_id, indicator_id) = 1", name="ck_monitoring_selections_target"),
        sa.ForeignKeyConstraint(["indicator_id"], ["monitoring_indicators.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["set_id"], ["monitoring_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "indicator_id", name="uq_monitoring_selections_indicator"),
        sa.UniqueConstraint("user_id", "set_id", name="uq_monitoring_selections_set"),
    )
    op.create_table(
        "monitoring_evaluations",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("set_id", sa.String(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("config_revision", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=False),
        sa.Column("requested_by", sa.String(), nullable=True),
        sa.Column("idempotency_key", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempt_token", sa.String(), nullable=True),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("authority_proof", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'superseded', 'cancelled')",
            name="ck_monitoring_evaluations_status",
        ),
        sa.ForeignKeyConstraint(["set_id"], ["monitoring_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("set_id", "idempotency_key", name="uq_monitoring_evaluations_request"),
        sa.UniqueConstraint("set_id", "sequence", name="uq_monitoring_evaluations_sequence"),
    )
    op.create_index(
        "ix_monitoring_evaluations_set_created", "monitoring_evaluations", ["set_id", "created_at"], unique=False
    )
    op.create_index(
        "uq_monitoring_evaluations_active",
        "monitoring_evaluations",
        ["set_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.create_table(
        "monitoring_evaluation_requests",
        sa.Column("set_id", sa.String(), nullable=False),
        sa.Column("request_key", sa.String(), nullable=False),
        sa.Column("evaluation_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["set_id"], ["monitoring_sets.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["evaluation_id"], ["monitoring_evaluations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("set_id", "request_key"),
    )
    op.create_table(
        "monitoring_findings",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("set_id", sa.String(), nullable=False),
        sa.Column("indicator_id", sa.String(), nullable=False),
        sa.Column("evaluation_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("attention_revision", sa.Integer(), nullable=False),
        sa.Column("headline", sa.Text(), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("severity", sa.String(), nullable=False),
        sa.Column(
            "evidence", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('open', 'resolved')", name="ck_monitoring_findings_status"),
        sa.CheckConstraint("version > 0 AND attention_revision > 0", name="ck_monitoring_findings_revisions"),
        sa.ForeignKeyConstraint(["evaluation_id"], ["monitoring_evaluations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["indicator_id"], ["monitoring_indicators.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["set_id"], ["monitoring_sets.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("indicator_id"),
    )
    op.create_index("ix_monitoring_findings_set", "monitoring_findings", ["set_id"], unique=False)
    op.create_table(
        "monitoring_finding_states",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=False),
        sa.Column("acknowledged_revision", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("snoozed_revision", sa.Integer(), nullable=True),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["finding_id"], ["monitoring_findings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "finding_id"),
    )
    op.create_table(
        "monitoring_delivery_receipts",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("client_id", sa.String(), nullable=False),
        sa.Column("finding_id", sa.String(), nullable=False),
        sa.Column("attention_revision", sa.Integer(), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["finding_id"], ["monitoring_findings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "client_id", "finding_id", "attention_revision"),
    )


def downgrade() -> None:
    op.drop_table("monitoring_delivery_receipts")
    op.drop_table("monitoring_finding_states")
    op.drop_index("ix_monitoring_findings_set", table_name="monitoring_findings")
    op.drop_table("monitoring_findings")
    op.drop_table("monitoring_evaluation_requests")
    op.drop_index("ix_monitoring_evaluations_set_created", table_name="monitoring_evaluations")
    op.drop_index(
        "uq_monitoring_evaluations_active",
        table_name="monitoring_evaluations",
        postgresql_where=sa.text("status IN ('queued', 'running')"),
    )
    op.drop_table("monitoring_evaluations")
    op.drop_table("monitoring_selections")
    op.drop_index("ix_monitoring_indicators_set", table_name="monitoring_indicators")
    op.drop_table("monitoring_indicators")
    op.drop_index("ix_monitoring_sets_due", table_name="monitoring_sets", postgresql_where=sa.text("enabled"))
    op.drop_index("ix_monitoring_sets_owner", table_name="monitoring_sets")
    op.drop_table("monitoring_sets")
