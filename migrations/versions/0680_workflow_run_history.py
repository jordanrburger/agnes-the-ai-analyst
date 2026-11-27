"""A workflow remembers its last finished and last successful live run; a run stores its previous success at start

Revision ID: 0680_workflow_run_history
Revises: 0679_workflow_run_reliability
Create Date: 2026-11-24
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0680_workflow_run_history"
down_revision: str | Sequence[str] | None = "0679_workflow_run_reliability"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "ix_workflow_runs_live_finished"
_PREDICATE = "parent_run_id IS NULL AND mode = 'live'"
_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
_CONCURRENT_BUILD_SQL = (
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON workflow_runs (artifact_id, finished_at DESC) "
    f"WHERE {_PREDICATE};"
)

_FUNCTION = """
CREATE FUNCTION workflow_runs_record_finish() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO workflow_run_history (artifact_id, last_finished_at, last_succeeded_at)
    VALUES (
        NEW.artifact_id,
        NEW.finished_at,
        CASE WHEN NEW.state = 'succeeded' THEN NEW.finished_at END
    )
    ON CONFLICT (artifact_id) DO UPDATE SET
        last_finished_at = GREATEST(workflow_run_history.last_finished_at, EXCLUDED.last_finished_at),
        last_succeeded_at = GREATEST(workflow_run_history.last_succeeded_at, EXCLUDED.last_succeeded_at);
    RETURN NULL;
END;
$$;
"""

_TRIGGER = """
CREATE TRIGGER trg_workflow_runs_record_finish
AFTER UPDATE OF finished_at ON workflow_runs
FOR EACH ROW
WHEN (NEW.parent_run_id IS NULL AND NEW.mode = 'live' AND NEW.finished_at IS NOT NULL AND OLD.finished_at IS NULL)
EXECUTE FUNCTION workflow_runs_record_finish();
"""

_BACKFILL = """
INSERT INTO workflow_run_history (artifact_id, last_finished_at, last_succeeded_at)
SELECT artifact_id, MAX(finished_at), MAX(finished_at) FILTER (WHERE state = 'succeeded')
FROM workflow_runs
WHERE parent_run_id IS NULL AND mode = 'live' AND finished_at IS NOT NULL
GROUP BY artifact_id
"""


def upgrade() -> None:
    op.create_table(
        "workflow_run_history",
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("last_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_succeeded_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("artifact_id", name="pk_workflow_run_history"),
    )
    op.add_column("workflow_runs", sa.Column("previous_success_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "workflow_runs",
        sa.Column("previous_success_recorded", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("workflow_activations", sa.Column("skipped_slot_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("workflow_activations", sa.Column("skipped_slot_reason", sa.String(), nullable=True))
    op.add_column(
        "workflow_activations",
        sa.Column("skipped_slots", sa.Integer(), nullable=False, server_default=sa.text("0")),
    )
    op.execute(_BACKFILL)
    op.execute(_FUNCTION)
    op.execute(_TRIGGER)
    large = (
        op.get_bind()
        .execute(sa.text("SELECT EXISTS (SELECT 1 FROM workflow_runs OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )
    if not large:
        op.create_index(
            INDEX_NAME,
            "workflow_runs",
            ["artifact_id", sa.text("finished_at DESC")],
            postgresql_where=sa.text(_PREDICATE),
            if_not_exists=True,
        )
        return
    logger.warning(
        "workflow_runs has over %d rows; skipping %s during the startup migration. Queries for a workflow's "
        "latest runs still work, more slowly. Run this once, off-peak: %s",
        _LARGE_TABLE_ROW_THRESHOLD,
        INDEX_NAME,
        _CONCURRENT_BUILD_SQL,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="workflow_runs", if_exists=True)
    op.execute("DROP TRIGGER IF EXISTS trg_workflow_runs_record_finish ON workflow_runs")
    op.execute("DROP FUNCTION IF EXISTS workflow_runs_record_finish()")
    op.drop_column("workflow_activations", "skipped_slots")
    op.drop_column("workflow_activations", "skipped_slot_reason")
    op.drop_column("workflow_activations", "skipped_slot_at")
    op.drop_column("workflow_runs", "previous_success_recorded")
    op.drop_column("workflow_runs", "previous_success_at")
    op.drop_table("workflow_run_history")
