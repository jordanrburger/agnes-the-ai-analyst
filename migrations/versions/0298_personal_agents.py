"""personal agent binding, batches, intents, outbox, digest, notes, rules and spend ledger

Revision ID: 0298_personal_agents
Revises: 0297_artifact_follows_and_events
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0298_personal_agents"
down_revision: str | Sequence[str] | None = "0297_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NOW = sa.text("CURRENT_TIMESTAMP")
_EMPTY_OBJECT = sa.text("'{}'::jsonb")
_EMPTY_ARRAY = sa.text("'[]'::jsonb")
_TS = sa.DateTime(timezone=True)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


_DESTINATIONS = ("pending", "sent", "uncertain", "skipped")


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "personal_agents" not in existing:
        op.create_table(
            "personal_agents",
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column(
                "agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False, unique=True
            ),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'active'")),
            sa.Column("checkpoint_position", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
            sa.Column("paused_reason", sa.String(), nullable=True),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("updated_at", _TS, nullable=False, server_default=_NOW),
            sa.CheckConstraint(_in("state", ("active", "paused")), name="ck_personal_agents_state"),
        )
    if "personal_agent_batches" not in existing:
        op.create_table(
            "personal_agent_batches",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("from_position", sa.BigInteger(), nullable=False),
            sa.Column("to_position", sa.BigInteger(), nullable=False),
            sa.Column("event_positions", JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'claimed'")),
            sa.Column("retry_at", _TS, nullable=True),
            sa.Column("defer_reason", sa.String(), nullable=True),
            sa.Column("job_id", sa.String(), nullable=True),
            sa.Column("run_id", sa.String(), nullable=True),
            sa.Column("claim_token", sa.String(), nullable=True),
            sa.Column("dispositions", JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
            sa.Column("read_deps", JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("finished_at", _TS, nullable=True),
            sa.CheckConstraint(
                _in("state", ("claimed", "running", "done", "deferred")), name="ck_personal_agent_batches_state"
            ),
        )
        op.create_index(
            "uq_personal_agent_batches_open",
            "personal_agent_batches",
            ["user_id"],
            unique=True,
            postgresql_where=sa.text("state IN ('claimed', 'running', 'deferred')"),
        )
        op.create_index("ix_personal_agent_batches_user_created", "personal_agent_batches", ["user_id", "created_at"])
    if "personal_agent_intents" not in existing:
        op.create_table(
            "personal_agent_intents",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column(
                "batch_id",
                sa.String(),
                sa.ForeignKey("personal_agent_batches.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("kind", sa.String(), nullable=False),
            sa.Column("semantic_key", sa.String(), nullable=False),
            sa.Column("payload", JSONB(), nullable=False, server_default=_EMPTY_OBJECT),
            sa.Column("deps", JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'staged'")),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.CheckConstraint(_in("kind", ("message", "note", "digest")), name="ck_personal_agent_intents_kind"),
            sa.CheckConstraint(_in("state", ("staged", "final", "dropped")), name="ck_personal_agent_intents_state"),
            sa.UniqueConstraint("batch_id", "kind", "semantic_key", name="uq_personal_agent_intents_key"),
        )
    if "personal_agent_outbox" not in existing:
        op.create_table(
            "personal_agent_outbox",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "intent_id",
                sa.String(),
                sa.ForeignKey("personal_agent_intents.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("url", sa.String(), nullable=True),
            sa.Column("importance", sa.String(), nullable=False, server_default=sa.text("'normal'")),
            sa.Column("inbox_state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("slack_state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("telegram_state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.CheckConstraint(_in("inbox_state", _DESTINATIONS), name="ck_personal_agent_outbox_inbox"),
            sa.CheckConstraint(_in("slack_state", _DESTINATIONS), name="ck_personal_agent_outbox_slack"),
            sa.CheckConstraint(_in("telegram_state", _DESTINATIONS), name="ck_personal_agent_outbox_telegram"),
            sa.CheckConstraint(_in("importance", ("normal", "high")), name="ck_personal_agent_outbox_importance"),
        )
        op.create_index("ix_personal_agent_outbox_user_created", "personal_agent_outbox", ["user_id", "created_at"])
    if "personal_agent_digest_items" not in existing:
        op.create_table(
            "personal_agent_digest_items",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "intent_id",
                sa.String(),
                sa.ForeignKey("personal_agent_intents.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("artifact_id", sa.String(), nullable=False),
            sa.Column("event_id", sa.String(), nullable=True),
            sa.Column("summary", sa.Text(), nullable=False),
            sa.Column("deps", JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.CheckConstraint(
                _in("state", ("pending", "claimed", "delivered", "dropped")),
                name="ck_personal_agent_digest_items_state",
            ),
        )
        op.create_index(
            "ix_personal_agent_digest_items_user_state", "personal_agent_digest_items", ["user_id", "state"]
        )
    if "personal_agent_notes" not in existing:
        op.create_table(
            "personal_agent_notes",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column(
                "intent_id",
                sa.String(),
                sa.ForeignKey("personal_agent_intents.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("deps", JSONB(), nullable=False, server_default=_EMPTY_ARRAY),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
        )
        op.create_index("ix_personal_agent_notes_user_created", "personal_agent_notes", ["user_id", "created_at"])
    if "personal_agent_rules" not in existing:
        op.create_table(
            "personal_agent_rules",
            sa.Column("id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("source_message_id", sa.String(), nullable=True),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("superseded_at", _TS, nullable=True),
            sa.UniqueConstraint("user_id", "version", name="uq_personal_agent_rules_version"),
        )
        op.create_index(
            "ix_personal_agent_rules_user_live",
            "personal_agent_rules",
            ["user_id"],
            postgresql_where=sa.text("superseded_at IS NULL"),
        )
    if "personal_agent_spend" not in existing:
        op.create_table(
            "personal_agent_spend",
            sa.Column("attempt_id", sa.String(), primary_key=True),
            sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("batch_id", sa.String(), nullable=True),
            sa.Column("period", sa.String(7), nullable=False),
            sa.Column("model", sa.String(), nullable=False),
            sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False),
            sa.Column("actual_usd", sa.Numeric(12, 6), nullable=True),
            sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'reserved'")),
            sa.Column("created_at", _TS, nullable=False, server_default=_NOW),
            sa.Column("settled_at", _TS, nullable=True),
            sa.CheckConstraint(_in("state", ("reserved", "settled", "unknown")), name="ck_personal_agent_spend_state"),
        )
        op.create_index("ix_personal_agent_spend_user_period", "personal_agent_spend", ["user_id", "period"])


def downgrade() -> None:
    for table in (
        "personal_agent_spend",
        "personal_agent_rules",
        "personal_agent_notes",
        "personal_agent_digest_items",
        "personal_agent_outbox",
        "personal_agent_intents",
        "personal_agent_batches",
        "personal_agents",
    ):
        op.drop_table(table)
