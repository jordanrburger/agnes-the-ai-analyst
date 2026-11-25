"""issue_connector_responder_event: write responder.changed only when the responder differs from the last move's

Revision ID: 0561_issue_connector_responder
Revises: 0560_issue_connector_feed
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0561_issue_connector_responder"
down_revision: str | Sequence[str] | None = "0560_issue_connector_feed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BODY = """
        IF EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = NEW.issue_id){changed} THEN
            PERFORM issue_connector_event_write(NEW.issue_id, 'responder.changed',
                jsonb_build_object('move_id', NEW.id, 'to_responder_id', NEW.to_responder_id,
                                   'to_responder_kind', NEW.to_responder_kind));
        END IF;
        RETURN NULL;
"""

_CHANGED = """
           AND NEW.to_responder_id IS DISTINCT FROM COALESCE(NEW.from_responder_id, (
               SELECT m.to_responder_id FROM issue_responder_moves m
               WHERE m.issue_id = NEW.issue_id AND m.id <> NEW.id
               ORDER BY m.created_at DESC, m.id DESC LIMIT 1))"""


_TRIGGER = "trg_issue_connector_event_responder"


def _replace(changed: str, when: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION issue_connector_event_on_responder() RETURNS trigger LANGUAGE plpgsql AS "
        f"$$\nBEGIN{_BODY.format(changed=changed)}END\n$$"
    )
    op.execute(f"DROP TRIGGER IF EXISTS {_TRIGGER} ON issue_responder_moves")
    op.execute(
        f"CREATE TRIGGER {_TRIGGER} AFTER INSERT ON issue_responder_moves FOR EACH ROW {when} "
        "EXECUTE FUNCTION issue_connector_event_on_responder()"
    )


def upgrade() -> None:
    _replace(_CHANGED, "")


def downgrade() -> None:
    _replace("", "WHEN (NEW.to_responder_id IS DISTINCT FROM NEW.from_responder_id)")
