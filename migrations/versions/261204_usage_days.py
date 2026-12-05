"""usage_days

Revision ID: 261204_usage_days
Revises: 261203_chat_model_provider, 261203_wf_task_delivered
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261204_usage_days"
down_revision: str | Sequence[str] | None = ("261203_chat_model_provider", "261203_wf_task_delivered")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TOKENS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_creation_tokens",
    "long_prompt_input_tokens",
    "long_prompt_output_tokens",
    "long_prompt_cache_read_tokens",
    "long_prompt_cache_creation_tokens",
)

_START_DAY = "CAST((started_at AT TIME ZONE 'UTC') AS DATE)"
_EVENT_DAY = "CAST((occurred_at AT TIME ZONE 'UTC') AS DATE)"

_TRIGGERS = (
    ("trg_usage_days_summary_ins", "usage_session_summary", "INSERT", "usage_days_mark_summary_ins"),
    ("trg_usage_days_summary_upd", "usage_session_summary", "UPDATE", "usage_days_mark_summary_upd"),
    ("trg_usage_days_summary_del", "usage_session_summary", "DELETE", "usage_days_mark_summary_del"),
    ("trg_usage_days_turn_days_ins", "usage_turn_days", "INSERT", "usage_days_mark_turn_days_ins"),
    ("trg_usage_days_turn_days_upd", "usage_turn_days", "UPDATE", "usage_days_mark_turn_days_upd"),
    ("trg_usage_days_turn_days_del", "usage_turn_days", "DELETE", "usage_days_mark_turn_days_del"),
    ("trg_usage_days_events_ins", "usage_events", "INSERT", "usage_days_mark_events_ins"),
    ("trg_usage_days_events_upd", "usage_events", "UPDATE", "usage_days_mark_events_upd"),
    ("trg_usage_days_events_del", "usage_events", "DELETE", "usage_days_mark_events_del"),
)


def _summary_marks(source: str) -> str:
    return (
        f"SELECT 'session', session_file, NULL::date FROM {source} "
        f"UNION SELECT 'summary_day', NULL, {_START_DAY} FROM {source} WHERE started_at IS NOT NULL"
    )


def _turn_day_marks(source: str) -> str:
    return f"SELECT 'session', session_file, NULL::date FROM {source}"


def _event_marks(source: str) -> str:
    return f"SELECT 'event_day', NULL, {_EVENT_DAY} FROM {source}"


def _function(name: str, body: str) -> str:
    return (
        f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$\n"
        f"BEGIN\n"
        f"    INSERT INTO usage_days_pending (kind, session_key, day)\n"
        f"    SELECT DISTINCT * FROM ({body}) marks;\n"
        f"    RETURN NULL;\n"
        f"END\n"
        f"$$"
    )


_FUNCTIONS = {
    "usage_days_mark_summary_ins": _summary_marks("new_rows"),
    "usage_days_mark_summary_upd": f"{_summary_marks('old_rows')} UNION {_summary_marks('new_rows')}",
    "usage_days_mark_summary_del": _summary_marks("old_rows"),
    "usage_days_mark_turn_days_ins": _turn_day_marks("new_rows"),
    "usage_days_mark_turn_days_upd": f"{_turn_day_marks('old_rows')} UNION {_turn_day_marks('new_rows')}",
    "usage_days_mark_turn_days_del": _turn_day_marks("old_rows"),
    "usage_days_mark_events_ins": _event_marks("new_rows"),
    "usage_days_mark_events_upd": f"{_event_marks('old_rows')} UNION {_event_marks('new_rows')}",
    "usage_days_mark_events_del": _event_marks("old_rows"),
}


def _transition(event: str) -> str:
    if event == "INSERT":
        return "NEW TABLE AS new_rows"
    if event == "DELETE":
        return "OLD TABLE AS old_rows"
    return "OLD TABLE AS old_rows NEW TABLE AS new_rows"


def _token_columns() -> list[sa.Column]:
    return [sa.Column(name, sa.BigInteger(), server_default=sa.text("0"), nullable=False) for name in _TOKENS]


def _counter(name: str) -> sa.Column:
    return sa.Column(name, sa.BigInteger(), server_default=sa.text("0"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "usage_activity_rows",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("session", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("model", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("turns", sa.BigInteger(), nullable=True),
        *_token_columns(),
        _counter("prompts"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_instant", sa.DateTime(timezone=True), nullable=False),
        sa.Column("in_range", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("session", "day", "model", "basis", name="pk_usage_activity_rows"),
    )
    op.create_index(
        "ix_usage_activity_rows_stray",
        "usage_activity_rows",
        ["day"],
        postgresql_where=sa.text("NOT in_range"),
    )
    op.create_index("ix_usage_activity_rows_user_day", "usage_activity_rows", ["user_id", "day"])

    op.create_table(
        "usage_activity_days",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("model", sa.Text(), server_default=sa.text("''"), nullable=False),
        *_token_columns(),
        _counter("prompts"),
        sa.PrimaryKeyConstraint("user_id", "day", "model", name="pk_usage_activity_days"),
    )
    op.create_index("ix_usage_activity_days_day", "usage_activity_days", ["day", "user_id"])

    op.create_table(
        "usage_activity_day_sessions",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("sessions", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "day", name="pk_usage_activity_day_sessions"),
    )
    op.create_index("ix_usage_activity_day_sessions_day", "usage_activity_day_sessions", ["day"])

    op.create_table(
        "usage_session_days",
        sa.Column("who", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=True),
        sa.Column("username", sa.Text(), nullable=True),
        _counter("active_seconds"),
        _counter("wall_seconds"),
        _counter("sessions"),
        _counter("prompts"),
        _counter("skill_invocations"),
        _counter("input_tokens"),
        _counter("output_tokens"),
        _counter("cache_read_tokens"),
        _counter("cache_creation_tokens"),
        _counter("calls"),
        _counter("tool_errors"),
        sa.Column("last_ended", sa.DateTime(timezone=True), nullable=True),
        _counter("unattributed_prompts"),
        _counter("unattributed_tokens"),
        sa.PrimaryKeyConstraint("who", "day", name="pk_usage_session_days"),
    )
    op.create_index("ix_usage_session_days_day", "usage_session_days", ["day"])

    op.create_table(
        "usage_event_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("who", sa.Text(), nullable=False),
        sa.Column("events", sa.BigInteger(), nullable=False),
        sa.Column("skill_events", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("day", "who", name="pk_usage_event_days"),
    )

    op.create_table(
        "usage_event_skill_days",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("skill_name", sa.Text(), nullable=False),
        sa.Column("events", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("day", "skill_name", name="pk_usage_event_skill_days"),
    )

    op.create_table(
        "usage_days_pending",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("session_key", sa.Text(), nullable=True),
        sa.Column("day", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_usage_days_pending"),
    )
    op.create_index("ix_usage_days_pending_key", "usage_days_pending", ["kind", "session_key", "day"])

    for name, body in _FUNCTIONS.items():
        op.execute(_function(name, body))
    for trigger, table, event, function in _TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger} AFTER {event} ON {table} REFERENCING {_transition(event)} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION {function}()"
        )


def downgrade() -> None:
    for trigger, table, _event, _function_name in reversed(_TRIGGERS):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
    for name in _FUNCTIONS:
        op.execute(f"DROP FUNCTION IF EXISTS {name}()")
    op.drop_index("ix_usage_days_pending_key", table_name="usage_days_pending")
    op.drop_table("usage_days_pending")
    op.drop_table("usage_event_skill_days")
    op.drop_table("usage_event_days")
    op.drop_index("ix_usage_session_days_day", table_name="usage_session_days")
    op.drop_table("usage_session_days")
    op.drop_index("ix_usage_activity_day_sessions_day", table_name="usage_activity_day_sessions")
    op.drop_table("usage_activity_day_sessions")
    op.drop_index("ix_usage_activity_days_day", table_name="usage_activity_days")
    op.drop_table("usage_activity_days")
    op.drop_index("ix_usage_activity_rows_user_day", table_name="usage_activity_rows")
    op.drop_index("ix_usage_activity_rows_stray", table_name="usage_activity_rows")
    op.drop_table("usage_activity_rows")
