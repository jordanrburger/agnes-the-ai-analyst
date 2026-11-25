"""issue_connector_feed: the events an Issue Connector reads, written by triggers for linked reports

Revision ID: 0560_issue_connector_feed
Revises: 0559_issue_connector_filing
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0560_issue_connector_feed"
down_revision: str | Sequence[str] | None = "0559_issue_connector_filing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = "'comment.created', 'status.changed', 'responder.changed', 'thread.requested'"

_FUNCTIONS = {
    "issue_connector_event_on_comment": """
        IF EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = NEW.issue_id) THEN
            PERFORM issue_connector_event_write(NEW.issue_id, 'comment.created',
                jsonb_build_object('comment_id', NEW.id));
        END IF;
        RETURN NULL;
    """,
    "issue_connector_event_on_status": """
        IF EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = NEW.id) THEN
            PERFORM issue_connector_event_write(NEW.id, 'status.changed',
                jsonb_build_object('from', OLD.status, 'to', NEW.status));
        END IF;
        RETURN NULL;
    """,
    "issue_connector_event_on_responder": """
        IF EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = NEW.issue_id) THEN
            PERFORM issue_connector_event_write(NEW.issue_id, 'responder.changed',
                jsonb_build_object('move_id', NEW.id, 'to_responder_id', NEW.to_responder_id,
                                   'to_responder_kind', NEW.to_responder_kind));
        END IF;
        RETURN NULL;
    """,
}

_WRITE = """
CREATE FUNCTION issue_connector_event_write(p_issue_id text, p_kind text, p_data jsonb) RETURNS void
LANGUAGE sql AS $$
    INSERT INTO issue_connector_events (event_id, issue_id, kind, data)
    VALUES ('ice_' || replace(gen_random_uuid()::text, '-', ''), p_issue_id, p_kind, p_data)
$$
"""

_TRIGGERS = (
    (
        "trg_issue_connector_event_comment",
        "AFTER INSERT ON issue_comments",
        "",
        "issue_connector_event_on_comment",
    ),
    (
        "trg_issue_connector_event_status",
        "AFTER UPDATE OF status ON issue_reports",
        "WHEN (OLD.status IS DISTINCT FROM NEW.status)",
        "issue_connector_event_on_status",
    ),
    (
        "trg_issue_connector_event_responder",
        "AFTER INSERT ON issue_responder_moves",
        "WHEN (NEW.to_responder_id IS DISTINCT FROM NEW.from_responder_id)",
        "issue_connector_event_on_responder",
    ),
)


def upgrade() -> None:
    op.execute(sa.schema.CreateSequence(sa.Sequence("issue_connector_event_position_seq")))
    op.create_table(
        "issue_connector_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("position", sa.BigInteger(), nullable=True),
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("connector_id", sa.String(), sa.ForeignKey("issue_connectors.id", ondelete="CASCADE"), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column(
            "occurred_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")
        ),
        sa.Column("positioned_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(f"kind IN ({_KINDS})", name="ck_issue_connector_events_kind"),
        sa.UniqueConstraint("event_id", name="uq_issue_connector_events_event_id"),
        sa.UniqueConstraint("position", name="uq_issue_connector_events_position"),
    )
    op.create_index(
        "idx_issue_connector_events_unpositioned",
        "issue_connector_events",
        ["id"],
        postgresql_where=sa.text("position IS NULL"),
    )
    op.create_index("idx_issue_connector_events_issue", "issue_connector_events", ["issue_id"])
    op.create_table(
        "issue_connector_feed_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("purged_through", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("head_position", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.CheckConstraint("id = 1", name="ck_issue_connector_feed_state_single"),
    )
    op.execute("INSERT INTO issue_connector_feed_state (id, purged_through) VALUES (1, 0)")
    op.execute(_WRITE)
    for name, body in _FUNCTIONS.items():
        op.execute(f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$\nBEGIN{body}END\n$$")
    for name, event, when, function in _TRIGGERS:
        op.execute(f"CREATE TRIGGER {name} {event} FOR EACH ROW {when} EXECUTE FUNCTION {function}()")


def downgrade() -> None:
    for name, event, _when, _function in _TRIGGERS:
        op.execute(f"DROP TRIGGER IF EXISTS {name} ON {event.rsplit(' ', 1)[1]}")
    for name in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}()")
    op.execute("DROP FUNCTION IF EXISTS issue_connector_event_write(text, text, jsonb)")
    op.drop_table("issue_connector_feed_state")
    op.drop_index("idx_issue_connector_events_issue", table_name="issue_connector_events")
    op.drop_index("idx_issue_connector_events_unpositioned", table_name="issue_connector_events")
    op.drop_table("issue_connector_events")
    op.execute(sa.schema.DropSequence(sa.Sequence("issue_connector_event_position_seq")))
