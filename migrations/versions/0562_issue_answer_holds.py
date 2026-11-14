"""issue_answer_holds: a triaged report waits for the answer-first connector before it is routed

Revision ID: 0562_issue_answer_holds
Revises: 0561_issue_connector_responder
Create Date: 2026-11-14
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0562_issue_answer_holds"
down_revision: str | Sequence[str] | None = "0561_issue_connector_responder"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = "'comment.created', 'status.changed', 'responder.changed', 'thread.requested'"
_KINDS_WITH_ANSWER = f"{_KINDS}, 'answer.requested'"
_KIND_CHECK = "ck_issue_connector_events_kind"

_BODY = """
        IF EXISTS (SELECT 1 FROM issue_connector_links WHERE issue_id = NEW.issue_id)
           AND NEW.to_responder_id IS DISTINCT FROM COALESCE(NEW.from_responder_id, (
               SELECT m.to_responder_id FROM issue_responder_moves m
               WHERE m.issue_id = NEW.issue_id AND m.id <> NEW.id
               ORDER BY m.created_at DESC, m.id DESC LIMIT 1)){held} THEN
            PERFORM issue_connector_event_write(NEW.issue_id, 'responder.changed',
                jsonb_build_object('move_id', NEW.id, 'to_responder_id', NEW.to_responder_id,
                                   'to_responder_kind', NEW.to_responder_kind));
        END IF;
        RETURN NULL;
"""

_NOT_HELD = """
           AND NOT EXISTS (SELECT 1 FROM issue_answer_holds h
                           WHERE h.issue_id = NEW.issue_id AND h.state IN ('answering', 'solved'))"""


def _responder_function(held: str) -> None:
    op.execute(
        "CREATE OR REPLACE FUNCTION issue_connector_event_on_responder() RETURNS trigger LANGUAGE plpgsql AS "
        f"$$\nBEGIN{_BODY.format(held=held)}END\n$$"
    )


def _kind_check(kinds: str) -> None:
    op.drop_constraint(_KIND_CHECK, "issue_connector_events", type_="check")
    op.create_check_constraint(_KIND_CHECK, "issue_connector_events", f"kind IN ({kinds})")


def upgrade() -> None:
    op.add_column(
        "issue_connectors", sa.Column("answers_first", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )
    op.add_column(
        "issue_connectors",
        sa.Column("answer_timeout_minutes", sa.Integer(), nullable=False, server_default=sa.text("15")),
    )
    op.create_check_constraint(
        "ck_issue_connectors_answer_timeout", "issue_connectors", "answer_timeout_minutes BETWEEN 1 AND 120"
    )
    op.create_index(
        "uq_issue_connectors_answers_first",
        "issue_connectors",
        ["answers_first"],
        unique=True,
        postgresql_where=sa.text("answers_first"),
    )
    op.create_table(
        "issue_answer_holds",
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column(
            "connector_id", sa.String(), sa.ForeignKey("issue_connectors.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("answer_by", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verdict", sa.String(), nullable=True),
        sa.Column(
            "answer_comment_id",
            sa.String(),
            sa.ForeignKey("issue_comments.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolve_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.CheckConstraint(
            "state IN ('answering', 'solved', 'routed', 'resolved', 'closed')", name="ck_issue_answer_holds_state"
        ),
        sa.CheckConstraint(
            "verdict IS NULL OR verdict IN ('solved', 'escalate')", name="ck_issue_answer_holds_verdict"
        ),
    )
    op.create_index(
        "idx_issue_answer_holds_answering",
        "issue_answer_holds",
        ["answer_by"],
        postgresql_where=sa.text("state = 'answering'"),
    )
    op.create_index(
        "idx_issue_answer_holds_solved",
        "issue_answer_holds",
        ["resolve_after"],
        postgresql_where=sa.text("state = 'solved'"),
    )
    _kind_check(_KINDS_WITH_ANSWER)
    _responder_function(_NOT_HELD)


def downgrade() -> None:
    _responder_function("")
    op.execute("DELETE FROM issue_connector_events WHERE kind = 'answer.requested'")
    _kind_check(_KINDS)
    op.drop_index("idx_issue_answer_holds_solved", table_name="issue_answer_holds")
    op.drop_index("idx_issue_answer_holds_answering", table_name="issue_answer_holds")
    op.drop_table("issue_answer_holds")
    op.drop_index("uq_issue_connectors_answers_first", table_name="issue_connectors")
    op.drop_constraint("ck_issue_connectors_answer_timeout", "issue_connectors", type_="check")
    op.drop_column("issue_connectors", "answer_timeout_minutes")
    op.drop_column("issue_connectors", "answers_first")
