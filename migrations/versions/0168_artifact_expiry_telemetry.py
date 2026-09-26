"""artifacts — expiry-reminder settings and usage-telemetry outbox (spec §1/§2 Data).

Four new columns on ``artifacts`` give an owner control over an expiry
reminder: ``expiry_reminder_days`` (how long before ``expires_at`` to warn,
NULL = the instance default, 0 = off), ``expiry_remind_editors`` (reach every Editor, not just the
owner), ``expiry_reminder_agent_id`` (an optional agent to notify instead of
or alongside a person) and ``expiry_revision`` — a monotonic counter bumped
by ``ArtifactService`` whenever something that changes WHEN the reminder is
due moves (``expires_at``, ``expiry_reminder_days``): the two new
``artifact_expiry_notices`` rows for a stale revision become moot, and the
revision on a fresh row is what a worker's ``UNIQUE`` constraint keys the
"already sent this exact reminder" check on rather than a wall-clock window.

``artifact_expiry_notices`` is a small outbox, one row per (artifact,
revision, phase) the ``expiring`` / ``expired`` reminder pass has committed to
send — ``insert_expiry_notice`` is the idempotency gate (a conflict means
"already claimed", not an error) and ``delivered_at`` / ``last_error`` record
the one delivery attempt. It cascades with its artifact: a deleted artifact's
history of reminders is meaningless once nothing remains to point a reader at.

``artifact_usage_events`` is a durable outbox for workspace usage telemetry
(open/comment/etc. on an artifact), decoupled from the delivery target so a
slow or down telemetry sink never blocks the request that produced the
event. ``artifact_id`` carries NO foreign key on purpose: an event must
outlive the artifact it names (deleting an artifact must not silently erase
what its usage record showed), so the column is a plain reference, resolved
best-effort by the reader of the outbox.

PG-ONLY (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend discipline"):
Alembic is the only schema step, no ``_vN_to_v(N+1)`` in ``src/db.py``.

Revision ID: 0168_artifact_expiry_telemetry
Revises: 0167_artifact_user_grants
Create Date: 2026-09-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0168_artifact_expiry_telemetry"
down_revision: str | None = "0167_artifact_user_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOTICES = "artifact_expiry_notices"
_EVENTS = "artifact_usage_events"


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if "artifacts" in tables:
        existing = {c["name"] for c in insp.get_columns("artifacts")}
        if "expiry_reminder_days" not in existing:
            op.add_column("artifacts", sa.Column("expiry_reminder_days", sa.Integer(), nullable=True))
            op.create_check_constraint(
                "ck_artifacts_expiry_reminder_days",
                "artifacts",
                "expiry_reminder_days IS NULL OR (expiry_reminder_days >= 0 AND expiry_reminder_days <= 365)",
            )
        if "expiry_remind_editors" not in existing:
            op.add_column(
                "artifacts",
                sa.Column("expiry_remind_editors", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            )
        if "expiry_reminder_agent_id" not in existing:
            op.add_column("artifacts", sa.Column("expiry_reminder_agent_id", sa.String(), nullable=True))
        if "expiry_revision" not in existing:
            op.add_column(
                "artifacts",
                sa.Column("expiry_revision", sa.Integer(), nullable=False, server_default=sa.text("0")),
            )

    if _NOTICES not in tables and "artifacts" in tables:
        op.create_table(
            _NOTICES,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("expiry_revision", sa.Integer(), nullable=False),
            sa.Column("phase", sa.String(), nullable=False),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
            ),
            sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
            sa.CheckConstraint("phase IN ('expiring', 'expired')", name="ck_artifact_expiry_notices_phase"),
            sa.UniqueConstraint(
                "artifact_id", "expiry_revision", "phase", name="uq_artifact_expiry_notices_artifact_rev_phase"
            ),
        )

    if _EVENTS not in tables:
        op.create_table(
            _EVENTS,
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("event_name", sa.String(), nullable=False),
            sa.Column("artifact_id", sa.String(), nullable=True),
            sa.Column("data_mode", sa.String(), nullable=True),
            sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("attributes", postgresql.JSONB(), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_error", sa.Text(), nullable=True),
        )
        op.create_index("ix_artifact_usage_events_sent_next", _EVENTS, ["sent_at", "next_attempt_at"])
        op.create_index("ix_artifact_usage_events_artifact_occurred", _EVENTS, ["artifact_id", "occurred_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if _EVENTS in tables:
        op.drop_table(_EVENTS)
    if _NOTICES in tables:
        op.drop_table(_NOTICES)
    if "artifacts" in tables:
        existing = {c["name"] for c in insp.get_columns("artifacts")}
        if "expiry_revision" in existing:
            op.drop_column("artifacts", "expiry_revision")
        if "expiry_reminder_agent_id" in existing:
            op.drop_column("artifacts", "expiry_reminder_agent_id")
        if "expiry_remind_editors" in existing:
            op.drop_column("artifacts", "expiry_remind_editors")
        if "expiry_reminder_days" in existing:
            op.drop_constraint("ck_artifacts_expiry_reminder_days", "artifacts", type_="check")
            op.drop_column("artifacts", "expiry_reminder_days")
