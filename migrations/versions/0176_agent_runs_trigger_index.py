"""Index agent_runs by the trigger that caused it.

The activity surface asks two questions this table had no index for:

  * "how did THIS schedule go last time" — `latest_for_trigger`, run once per
    schedule on every `/agents/activity` load and every `GET /api/v1/agent-
    schedules` (CLI and MCP calls included);
  * "which of these conversations did nobody start" —
    `session_ids_for_trigger_kinds`, run once per conversation-list fetch,
    which `rail_history.js` issues on every rail page.

Neither is served by the two indexes `0121_agent_runs` shipped
(`(agent_id, started_at)` and `(owner_user_id, status)`), so both were
sequential scans over a table that grows with every run of every agent on the
instance — the one table in this feature with no natural ceiling.

`(trigger_kind, trigger_ref, started_at DESC)` covers the first outright: the
equality pair is the prefix and the ordering matches, so "newest run for this
schedule" is a single index seek. The second is an `IN` over `session_id`,
which gets its own index rather than riding this one.

PG-only, like the table (A3 PG-first ratchet): no `src/db.py` ladder step.

Revision ID: 0176_agent_runs_trigger_index
Revises: 0175_google_group_sync_state
"""

from __future__ import annotations

from alembic import op

revision: str = "0176_agent_runs_trigger_index"
down_revision: str | None = "0175_google_group_sync_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_agent_runs_trigger",
        "agent_runs",
        ["trigger_kind", "trigger_ref", "started_at"],
        unique=False,
        postgresql_using="btree",
    )
    op.create_index(
        "ix_agent_runs_session",
        "agent_runs",
        ["session_id"],
        unique=False,
        postgresql_using="btree",
    )


def downgrade() -> None:
    op.drop_index("ix_agent_runs_session", table_name="agent_runs")
    op.drop_index("ix_agent_runs_trigger", table_name="agent_runs")
