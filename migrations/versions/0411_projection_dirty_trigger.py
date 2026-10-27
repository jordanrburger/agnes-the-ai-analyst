"""client session events: every write marks the earliest event time it changed on its session

Revision ID: 0411_projection_dirty_trigger
Revises: 0410_client_session_projections
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0411_projection_dirty_trigger"
down_revision: str | Sequence[str] | None = "0410_client_session_projections"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FUNCTION = """
CREATE FUNCTION client_session_events_mark_projection() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        UPDATE client_sessions s SET projection_dirty_from = m.at
        FROM (SELECT session_id, min(occurred_at) AS at FROM cse_new_events GROUP BY session_id) m
        WHERE s.id = m.session_id AND (s.projection_dirty_from IS NULL OR s.projection_dirty_from > m.at);
    ELSIF TG_OP = 'DELETE' THEN
        UPDATE client_sessions s SET projection_dirty_from = m.at
        FROM (SELECT session_id, min(occurred_at) AS at FROM cse_old_events GROUP BY session_id) m
        WHERE s.id = m.session_id AND (s.projection_dirty_from IS NULL OR s.projection_dirty_from > m.at);
    ELSE
        UPDATE client_sessions s SET projection_dirty_from = m.at
        FROM (
            SELECT session_id, min(occurred_at) AS at
            FROM (
                SELECT session_id, occurred_at FROM cse_new_events
                UNION ALL
                SELECT session_id, occurred_at FROM cse_old_events
            ) x
            GROUP BY session_id
        ) m
        WHERE s.id = m.session_id AND (s.projection_dirty_from IS NULL OR s.projection_dirty_from > m.at);
    END IF;
    RETURN NULL;
END
$$
"""

_TRIGGERS = (
    ("trg_client_session_events_mark_insert", "AFTER INSERT", "NEW TABLE AS cse_new_events"),
    ("trg_client_session_events_mark_delete", "AFTER DELETE", "OLD TABLE AS cse_old_events"),
    (
        "trg_client_session_events_mark_update",
        "AFTER UPDATE",
        "OLD TABLE AS cse_old_events NEW TABLE AS cse_new_events",
    ),
)


def upgrade() -> None:
    op.execute(_FUNCTION)
    for name, event, referencing in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {name} {event} ON client_session_events REFERENCING {referencing} "
            "FOR EACH STATEMENT EXECUTE FUNCTION client_session_events_mark_projection()"
        )


def downgrade() -> None:
    for name, _event, _referencing in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON client_session_events")
    op.execute("DROP FUNCTION IF EXISTS client_session_events_mark_projection()")
