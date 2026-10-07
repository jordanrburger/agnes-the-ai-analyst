from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0217_notifications_resolution"
down_revision: str | None = "0216_admin_queue_notify_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("notifications", sa.Column("resolution", sa.Text(), nullable=True))
    op.create_index(
        "idx_notifications_target",
        "notifications",
        ["kind", "target_type", "target_id"],
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.execute(
        "UPDATE notifications n SET target_type = 'agent_schedule', target_id = r.trigger_ref "
        "FROM agent_runs r "
        "WHERE n.kind = 'agent_schedule_attention' AND n.target_type = 'agent_run' "
        "AND r.id = n.target_id AND r.trigger_ref IS NOT NULL"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Nothing is waiting any more' "
        "WHERE n.kind = 'agent_schedule_attention' AND n.resolved_at IS NULL AND NOT EXISTS ("
        "SELECT 1 FROM agent_runs r "
        "JOIN agent_schedules s ON s.id = r.trigger_ref "
        "JOIN agents a ON a.id = s.agent_id AND a.deleted_at IS NULL "
        "WHERE r.trigger_kind = 'schedule' AND r.trigger_ref = n.target_id "
        "AND r.triggered_by_user_id IS NULL AND r.acknowledged_at IS NULL "
        "AND r.status IN ('failed', 'needs_input', 'needs_attention'))"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Replaced by a newer reminder' "
        "WHERE n.kind = 'artifact_expiry' AND n.resolved_at IS NULL AND EXISTS ("
        "SELECT 1 FROM notifications newer WHERE newer.kind = 'artifact_expiry' "
        "AND newer.user_id = n.user_id AND newer.target_id = n.target_id "
        "AND (newer.created_at, newer.id) > (n.created_at, n.id))"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'No longer expiring' "
        "WHERE n.kind = 'artifact_expiry' AND n.resolved_at IS NULL AND NOT EXISTS ("
        "SELECT 1 FROM artifacts a WHERE a.id = n.target_id AND a.status = 'final' AND a.expires_at IS NOT NULL)"
    )
    op.execute(
        "UPDATE notifications n SET resolved_at = now(), resolution = 'Reviewed again' "
        "WHERE n.kind = 'artifact_code_review' AND n.resolved_at IS NULL AND NOT EXISTS ("
        "SELECT 1 FROM artifact_versions v "
        "WHERE v.artifact_id = split_part(n.event_key, ':', 2) "
        "AND CAST(v.number AS text) = split_part(n.event_key, ':', 3) "
        "AND v.code_review_state = split_part(n.event_key, ':', 4))"
    )


def downgrade() -> None:
    op.drop_index("idx_notifications_target", table_name="notifications")
    op.drop_column("notifications", "resolution")
