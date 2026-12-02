"""brain_test_data: hidden test data of Brain Score runs, and the test_run_id tag on the tables the Brain writes

Revision ID: 0728_brain_test_data
Revises: 0727_chat_scoring_binding
Create Date: 2026-12-02
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from types import ModuleType

import sqlalchemy as sa
from alembic import op
from alembic.script import ScriptDirectory

revision: str = "0728_brain_test_data"
down_revision: str | Sequence[str] | None = "0727_chat_scoring_binding"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000
TAGGED = (
    "chat_card_facts",
    "decision_offers",
    "decision_request_votes",
    "decision_requests",
    "company_decision_usage",
    "company_decisions",
    "memory_question_asks",
    "memory_open_questions",
    "memory_open_question_groups",
    "memory_item_usage",
    "memory_item_dismissals",
    "memory_item_links",
    "memory_item_domains",
    "memory_item_revisions",
    "memory_items",
    "improvement_proposal_evidence",
    "improvement_proposals",
    "memory_signal_placements",
    "memory_signal_captures",
    "memory_signals",
    "fast_path_decisions",
    "session_facet_embeddings",
    "session_facets",
    "chat_messages",
    "chat_sessions",
)


_PATHS_SELECT = """
SELECT
    f.source,
    f.thread_id,
    CASE
        WHEN f.is_probe THEN 'probe'
        WHEN topic.id IS NOT NULL THEN 'placed'
        ELSE 'unplaced'
    END AS placement,
    a.run_id,
    a.topic_id AS cluster_id,
    topic.id AS topic_id,
    topic.name AS topic_name,
    category.id AS category_id,
    category.name AS category_name,
    theme.id AS theme_id,
    theme.name AS theme_name
FROM session_facets f
LEFT JOIN (
    SELECT id FROM session_topic_runs
    WHERE status = 'active'
    ORDER BY completed_at DESC
    LIMIT 1
) r ON TRUE
LEFT JOIN session_topic_assignments a
    ON a.run_id = r.id AND a.source = f.source AND a.thread_id = f.thread_id AND NOT f.is_probe
LEFT JOIN session_topics t
    ON t.run_id = a.run_id AND t.topic_id = a.topic_id
LEFT JOIN session_taxonomy_nodes linked
    ON linked.id = t.node_id
LEFT JOIN session_taxonomy_nodes topic
    ON topic.id = CASE WHEN linked.status = 'merged' THEN linked.merged_into_id ELSE linked.id END
    AND topic.level = 'topic'
    AND topic.status IN ('active', 'dormant')
LEFT JOIN session_taxonomy_nodes category
    ON category.id = topic.parent_id AND category.level = 'category' AND category.status = 'active'
LEFT JOIN session_taxonomy_nodes theme
    ON theme.id = category.parent_id AND theme.level = 'theme' AND theme.status = 'active'
"""


def _paths_view(where: str) -> str:
    return f"CREATE OR REPLACE VIEW session_conversation_paths AS {_PATHS_SELECT}{where}"


def _index_name(table: str) -> str:
    return f"ix_{table}_test_run"


def _small_only_index_sql(table: str) -> str:
    return (
        f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM {table} OFFSET {_LARGE_TABLE_ROW_THRESHOLD}) THEN "
        f"CREATE INDEX IF NOT EXISTS {_index_name(table)} ON {table} (test_run_id) WHERE test_run_id IS NOT NULL; "
        "END IF; END $$"
    )


def _large(table: str) -> bool:
    return bool(
        op.get_bind()
        .execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table} OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD})
        .scalar()
    )


_PRIVATE_TURN = "s.id = {chat}.chat_id AND s.private_since IS NOT NULL"
_HIDDEN_TURN = "s.id = {chat}.chat_id AND (s.private_since IS NOT NULL OR s.test_run_id IS NOT NULL)"
_REAL_FACETS = ("AND NOT is_probe\n", "AND NOT is_probe\n      AND test_run_id IS NULL\n")


def _module(revision_id: str) -> ModuleType:
    return ScriptDirectory.from_config(op.get_context().config).get_revision(revision_id).module


def _replaced(definition: str, old: str, new: str) -> str:
    if old not in definition:
        raise RuntimeError(f"view definition no longer contains {old!r}")
    return definition.replace(old, new)


def _ops_views(hidden: bool) -> dict[str, str]:
    recent = _module("0543_ops_turn_outcome_usage")._definition()
    daily = _module("0471_ops_turn_outcomes_daily")._definition()
    brain_use = _module("0645_session_facets_brain_use").DEFINITION
    if not hidden:
        return {"ops_turn_outcomes_recent": recent, "ops_turn_outcomes_daily": daily, "ops_brain_use_daily": brain_use}
    return {
        "ops_turn_outcomes_recent": _replaced(
            recent, _PRIVATE_TURN.format(chat="chat_turns"), _HIDDEN_TURN.format(chat="chat_turns")
        ),
        "ops_turn_outcomes_daily": _replaced(daily, _PRIVATE_TURN.format(chat="t"), _HIDDEN_TURN.format(chat="t")),
        "ops_brain_use_daily": _replaced(brain_use, *_REAL_FACETS),
    }


def upgrade() -> None:
    op.create_table(
        "brain_test_data",
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_brain_test_data_expiry",
        "brain_test_data",
        ["expires_at"],
        postgresql_where=sa.text("deleted_at IS NULL"),
    )
    op.execute("SET LOCAL lock_timeout = '5s'")
    parents_first = tuple(reversed(TAGGED))
    offline = op.get_context().as_sql
    large = set() if offline else {table for table in parents_first if _large(table)}
    for table in parents_first:
        op.add_column(table, sa.Column("test_run_id", sa.String(), nullable=True))
    for table in parents_first:
        if offline:
            op.execute(_small_only_index_sql(table))
            continue
        name = _index_name(table)
        if table not in large:
            op.create_index(
                name, table, ["test_run_id"], postgresql_where=sa.text("test_run_id IS NOT NULL"), if_not_exists=True
            )
            continue
        logger.warning(
            "%s has over %d rows; skipping the %s index during the startup migration. Real reads do not need it; "
            "deleting a run's hidden test data then scans %s once. Run this once, off-peak: "
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS %s ON %s (test_run_id) WHERE test_run_id IS NOT NULL;",
            table,
            _LARGE_TABLE_ROW_THRESHOLD,
            name,
            table,
            name,
            table,
        )
    op.execute(_paths_view("WHERE f.test_run_id IS NULL\n"))
    for view, definition in _ops_views(hidden=True).items():
        op.execute(f"CREATE OR REPLACE VIEW {view} AS {definition}")


def downgrade() -> None:
    for view, definition in _ops_views(hidden=False).items():
        op.execute(f"CREATE OR REPLACE VIEW {view} AS {definition}")
    op.execute(_paths_view(""))
    for table in reversed(TAGGED):
        op.drop_index(_index_name(table), table_name=table, if_exists=True)
        op.drop_column(table, "test_run_id")
    op.drop_index("ix_brain_test_data_expiry", table_name="brain_test_data")
    op.drop_table("brain_test_data")
