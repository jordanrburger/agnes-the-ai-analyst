"""event_day_deltas

Revision ID: 261207_event_day_deltas
Revises: 261204_data_app_ownership_offers, 261204_merge_pin_series_heads, 261207_brain_test_item_shadows
Create Date: 2026-12-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261207_event_day_deltas"
down_revision: str | Sequence[str] | None = (
    "261204_data_app_ownership_offers",
    "261204_merge_pin_series_heads",
    "261207_brain_test_item_shadows",
)
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_EVENT_DAY = "CAST((occurred_at AT TIME ZONE 'UTC') AS DATE)"
_USAGE_DAYS_LOCK = 0x75646179


def _signed(source: str, sign: str) -> str:
    return (
        f"SELECT {_EVENT_DAY} AS day, COALESCE(user_id, username) AS who, skill_name, {sign}1 AS events, "
        f"CASE WHEN skill_name IS NOT NULL THEN {sign}1 ELSE 0 END AS skill_events FROM {source}"
    )


def _deltas(*sources: str) -> str:
    return " UNION ALL ".join(sources)


_FUNCTIONS = {
    "usage_days_mark_events_ins": _deltas(_signed("new_rows", "")),
    "usage_days_mark_events_upd": _deltas(_signed("old_rows", "-"), _signed("new_rows", "")),
    "usage_days_mark_events_del": _deltas(_signed("old_rows", "-")),
}

_MARK_FUNCTIONS = {
    "usage_days_mark_events_ins": f"SELECT 'event_day', NULL, {_EVENT_DAY} FROM new_rows",
    "usage_days_mark_events_upd": (
        f"SELECT 'event_day', NULL, {_EVENT_DAY} FROM old_rows "
        f"UNION SELECT 'event_day', NULL, {_EVENT_DAY} FROM new_rows"
    ),
    "usage_days_mark_events_del": f"SELECT 'event_day', NULL, {_EVENT_DAY} FROM old_rows",
}


def _delta_function(name: str, body: str) -> str:
    return (
        f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$\n"
        f"BEGIN\n"
        f"    INSERT INTO usage_event_day_deltas (day, who, skill_name, events, skill_events)\n"
        f"    WITH signed AS ({body})\n"
        f"    SELECT day, who, NULL, SUM(events), SUM(skill_events) FROM signed\n"
        f"    GROUP BY day, who HAVING SUM(events) <> 0 OR SUM(skill_events) <> 0\n"
        f"    UNION ALL\n"
        f"    SELECT day, NULL, skill_name, SUM(events), 0 FROM signed WHERE skill_name IS NOT NULL\n"
        f"    GROUP BY day, skill_name HAVING SUM(events) <> 0;\n"
        f"    RETURN NULL;\n"
        f"END\n"
        f"$$"
    )


def _mark_function(name: str, body: str) -> str:
    return (
        f"CREATE OR REPLACE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$\n"
        f"BEGIN\n"
        f"    INSERT INTO usage_days_pending (kind, session_key, day)\n"
        f"    SELECT DISTINCT * FROM ({body}) marks;\n"
        f"    RETURN NULL;\n"
        f"END\n"
        f"$$"
    )


def _reset_events() -> None:
    op.execute("DELETE FROM usage_days_pending WHERE kind = 'event_day'")
    op.execute(
        "DELETE FROM session_processor_state "
        "WHERE processor_name IN ('usage_days_events', 'usage_days_event_counts') AND session_file = '__rollup__'"
    )


def _people_table(name: str) -> None:
    op.create_table(
        name,
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("who", sa.Text(), nullable=False),
        sa.Column("events", sa.BigInteger(), nullable=False),
        sa.Column("skill_events", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("day", "who", name=f"pk_{name}"),
    )


def _skills_table(name: str) -> None:
    op.create_table(
        name,
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("skill_name", sa.Text(), nullable=False),
        sa.Column("events", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("day", "skill_name", name=f"pk_{name}"),
    )


def _wait_for_usage_days_writers() -> None:
    op.execute(f"SELECT pg_advisory_xact_lock(CAST({_USAGE_DAYS_LOCK} AS bigint))")


def upgrade() -> None:
    _wait_for_usage_days_writers()
    _people_table("usage_event_counts")
    _skills_table("usage_skill_event_counts")
    op.create_table(
        "usage_event_day_deltas",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("who", sa.Text(), nullable=True),
        sa.Column("skill_name", sa.Text(), nullable=True),
        sa.Column("events", sa.BigInteger(), nullable=False),
        sa.Column("skill_events", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_usage_event_day_deltas"),
        sa.CheckConstraint("(who IS NULL) <> (skill_name IS NULL)", name="ck_usage_event_day_deltas_one_key"),
    )
    for name, body in _FUNCTIONS.items():
        op.execute(_delta_function(name, body))
    op.drop_table("usage_event_skill_days")
    op.drop_table("usage_event_days")
    _reset_events()


def downgrade() -> None:
    _wait_for_usage_days_writers()
    _people_table("usage_event_days")
    _skills_table("usage_event_skill_days")
    for name, body in _MARK_FUNCTIONS.items():
        op.execute(_mark_function(name, body))
    op.drop_table("usage_event_day_deltas")
    op.drop_table("usage_skill_event_counts")
    op.drop_table("usage_event_counts")
    _reset_events()
