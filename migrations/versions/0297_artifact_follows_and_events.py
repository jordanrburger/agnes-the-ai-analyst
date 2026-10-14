"""artifact events, follows and personal agent settings

Revision ID: 0297_artifact_follows_and_events
Revises: 0296_memory_signal_consumption
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0297_artifact_follows_and_events"
down_revision: str | Sequence[str] | None = "0296_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")


def upgrade() -> None:
    bind = op.get_bind()
    existing = set(sa.inspect(bind).get_table_names())
    op.execute(sa.schema.CreateSequence(sa.Sequence("artifact_event_position_seq"), if_not_exists=True))
    if "artifact_events" not in existing:
        op.create_table(
            "artifact_events",
            sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
            sa.Column("position", sa.BigInteger(), nullable=True, unique=True),
            sa.Column("event_id", sa.String(), nullable=False, unique=True),
            sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("audience", sa.String(), nullable=False),
            sa.Column("actor_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("actor_agent_id", sa.String(), nullable=True),
            sa.Column("target_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
            sa.Column("thread_id", sa.String(), nullable=True),
            sa.Column("comment_id", sa.String(), nullable=True),
            sa.Column("source_ref", sa.String(), nullable=True),
            sa.Column("detail", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
            sa.Column("positioned_at", sa.DateTime(timezone=True), nullable=True),
            sa.CheckConstraint(
                "kind IN ('version', 'status', 'comment', 'mention', 'share')", name="ck_artifact_events_kind"
            ),
            sa.CheckConstraint("audience IN ('followers', 'recipient')", name="ck_artifact_events_audience"),
        )
        op.create_index("ix_artifact_events_artifact_position", "artifact_events", ["artifact_id", "position"])
        op.create_index("ix_artifact_events_target_position", "artifact_events", ["target_user_id", "position"])
        op.create_index(
            "ix_artifact_events_unpositioned",
            "artifact_events",
            ["id"],
            postgresql_where=sa.text("position IS NULL"),
        )
        op.create_index("ix_artifact_events_created", "artifact_events", ["created_at"])
    if "artifact_follows" not in existing:
        op.create_table(
            "artifact_follows",
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("source", sa.String(), nullable=False),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'active'")),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
            sa.Column("last_interaction_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("state_changed_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
            sa.CheckConstraint(
                "source IN ('manual', 'created', 'published', 'share', 'mention', 'comment', 'reply', 'open')",
                name="ck_artifact_follows_source",
            ),
            sa.CheckConstraint("state IN ('active', 'suppressed', 'skipped_limit')", name="ck_artifact_follows_state"),
        )
        op.create_index("ix_artifact_follows_user_state", "artifact_follows", ["user_id", "state"])
    if "personal_agent_settings" not in existing:
        op.create_table(
            "personal_agent_settings",
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("auto_follow", sa.Boolean(), nullable=False, server_default=sa.text("true")),
            sa.Column("backfill_state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("backfill_done_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("digest_local_time", sa.String(), nullable=False, server_default=sa.text("'08:00'")),
            sa.Column("timezone", sa.String(), nullable=True),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=_NOW),
            sa.CheckConstraint(
                "backfill_state IN ('pending', 'running', 'done')", name="ck_personal_agent_settings_backfill"
            ),
        )


def downgrade() -> None:
    op.drop_table("personal_agent_settings")
    op.drop_table("artifact_follows")
    op.drop_table("artifact_events")
    op.execute(sa.schema.DropSequence(sa.Sequence("artifact_event_position_seq"), if_exists=True))
