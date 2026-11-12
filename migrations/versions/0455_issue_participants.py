"""Issue reports: participants besides the reporter, their history, their sends to the support tracker

Also widens the comment send queue's partial index to the `participant` kind, which the outbound queue now sends.

Revision ID: 0455_issue_participants
Revises: 0454_artifact_collection_reader
Create Date: 2026-10-31
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0455_issue_participants"
down_revision: str | Sequence[str] | None = "0454_artifact_collection_reader"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEND_INDEX = "idx_issue_comments_send_pending"
_SEND_COLUMNS = ["issue_id", "created_at", "id", "next_attempt_at"]
_OLD_PREDICATE = "author_kind IN ('reporter', 'admin') AND external_comment_id IS NULL AND external_error IS NULL"
_NEW_PREDICATE = (
    "author_kind IN ('reporter', 'admin', 'participant') AND external_comment_id IS NULL AND external_error IS NULL"
)


def _send_index(predicate: str) -> None:
    op.drop_index(_SEND_INDEX, table_name="issue_comments")
    op.create_index(_SEND_INDEX, "issue_comments", _SEND_COLUMNS, postgresql_where=sa.text(predicate))


def upgrade() -> None:
    op.create_table(
        "issue_participants",
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("added_by", sa.String(), nullable=True),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'agnes'")),
        sa.Column("external_participant_id", sa.String(), nullable=True),
        sa.Column("tracker_key", sa.String(), nullable=True),
        sa.CheckConstraint("source IN ('agnes', 'support_tracker')", name="ck_issue_participants_source"),
    )
    op.create_index("idx_issue_participants_user", "issue_participants", ["user_id", "issue_id"])
    op.create_table(
        "issue_participant_events",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("email", sa.String(), nullable=True),
        sa.Column("actor_id", sa.String(), nullable=True),
        sa.Column("source", sa.String(), nullable=False, server_default=sa.text("'agnes'")),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint(
            "event IN ('added', 'removed', 'left', 'skipped', 'not_on_ticket')",
            name="ck_issue_participant_events_event",
        ),
        sa.CheckConstraint("source IN ('agnes', 'support_tracker')", name="ck_issue_participant_events_source"),
    )
    op.create_index("idx_issue_participant_events_issue", "issue_participant_events", ["issue_id", "at"])
    op.create_table(
        "issue_participant_sends",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("issue_id", sa.String(), sa.ForeignKey("issue_reports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=True),
        sa.Column("external_participant_id", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "next_attempt_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("action IN ('add', 'remove')", name="ck_issue_participant_sends_action"),
    )
    op.create_index(
        "idx_issue_participant_sends_pending",
        "issue_participant_sends",
        ["issue_id", "user_id", "created_at"],
        postgresql_where=sa.text("answered_at IS NULL AND error IS NULL"),
    )
    _send_index(_NEW_PREDICATE)


def downgrade() -> None:
    _send_index(_OLD_PREDICATE)
    op.drop_index("idx_issue_participant_sends_pending", table_name="issue_participant_sends")
    op.drop_table("issue_participant_sends")
    op.drop_index("idx_issue_participant_events_issue", table_name="issue_participant_events")
    op.drop_table("issue_participant_events")
    op.drop_index("idx_issue_participants_user", table_name="issue_participants")
    op.drop_table("issue_participants")
