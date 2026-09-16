"""The Slack disclosure notice has to see the scope the runtime enforces.

A thread answered by a channel-bound agent gets one line telling people the
answer used the AGENT OWNER's data access rather than their own, when any
table in the agent's reach carries an access policy
(`_notify_policied_scope` in `services/slack_bot/events.py`).

It read the agent's `knowledge` JSON column, and the two writers disagree
about where a scope lives: the builder writes that column AND `agent_scope`
rows; `/api/v1/agents` and `agnes agent scope set` write the rows only, and
`PUT /scope` replaces the rows without touching the column. The runtime
resolves authority from the rows alone (`_resolve_selected`), so the rows are
the truth: for a governance-created agent the column was empty and the notice
was silently dropped, and for a builder-created agent later rescoped through
governance the column was stale.

The column is the fallback for the two cases the rows cannot answer — the
scope read failed, or the agent predates the builder mirroring its
declaration into rows (a channel-bound agent always has at least its
`slack_channel` row, so "no rows" means legacy, not "scope cleared").

Found by an adversarial review of PR #2389 as a sibling of the chat landing's
own version of this bug.
"""

from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def notify(monkeypatch):
    """Run `_notify_policied_scope` and report what it posted and what it asked
    the disclosure helper about."""
    from services.slack_bot import events

    def run(agent_row, *, scope_rows, policied, scope_read_fails=False, registry=(), owner_reach=None):
        posted: list = []
        asked: list = []

        async def _reply(channel, thread_ts, text, **kw):
            posted.append(text)

        class _Agents:
            def get_scope(self, agent_id):
                if scope_read_fails:
                    raise RuntimeError("scope store is down")
                return list(scope_rows)

        import src.repositories as repos

        class _Registry:
            def list_all(self):
                return [dict(r) for r in registry]

        from src import rbac

        monkeypatch.setattr(events, "send_thread_reply", _reply)
        monkeypatch.setattr(repos, "agents_repo", lambda: _Agents())
        monkeypatch.setattr(repos, "table_registry_repo", lambda: _Registry())
        # `None` is the admin's "all"; a list is the stack-gated reach.
        monkeypatch.setattr(rbac, "get_accessible_tables", lambda user, conn=None: owner_reach)

        import app.services.agent_ingredients as ingredients

        def _disclose(knowledge, owner, *, table_ids=None):
            asked.append({"knowledge": list(knowledge), "table_ids": list(table_ids or [])})
            return list(policied)

        monkeypatch.setattr(ingredients, "policy_disclosure_for_knowledge", _disclose)
        asyncio.run(events._notify_policied_scope("C1", "1.0", agent_row, {"id": "u1"}))
        return posted, asked

    return run


POLICIED = [{"table_id": "t1", "name": "invoices"}]
CHANNEL_ROW = {"item_type": "slack_channel", "item_id": "C1"}


class TestWhereTheScopeIsRead:
    def test_a_builder_written_scope_posts_the_notice(self, notify):
        """The builder writes the column AND the rows; the rows are what is read."""
        posted, asked = notify(
            {"id": "a1", "knowledge": '["pkg_1"]'},
            scope_rows=[CHANNEL_ROW, {"item_type": "data_package", "item_id": "pkg_1"}],
            policied=POLICIED,
        )
        assert len(posted) == 1
        assert "invoices" in posted[0]
        assert asked == [{"knowledge": ["pkg_1"], "table_ids": []}]

    def test_a_governance_written_scope_posts_it_too(self, notify):
        """The original bug: `knowledge` is empty and the scope lives in `agent_scope`."""
        posted, asked = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[CHANNEL_ROW, {"item_type": "data_package", "item_id": "pkg_1"}],
            policied=POLICIED,
        )
        assert len(posted) == 1, "the disclosure notice was dropped for a governance-scoped agent"
        assert "invoices" in posted[0]
        assert asked[0]["knowledge"] == ["pkg_1"]

    def test_the_rows_win_over_a_stale_column(self, notify):
        """A builder-created agent rescoped through `PUT /scope`: the column
        still says `old`, the rows (what the runtime enforces) say `new`. The
        notice must be computed over `new` — asking about `old` would disclose
        a table the answer never touches and miss the one it does."""
        _posted, asked = notify(
            {"id": "a1", "knowledge": '["pkg_old"]'},
            scope_rows=[CHANNEL_ROW, {"item_type": "data_package", "item_id": "pkg_new"}],
            policied=POLICIED,
        )
        assert asked == [{"knowledge": ["pkg_new"], "table_ids": []}]

    def test_a_bare_table_row_is_disclosed_too(self, notify):
        """`agnes agent scope set --table invoices` writes a ('table', id) row
        the runtime enforces directly. It is not `knowledge`, so hydration
        alone left it invisible and a policied table reached that way got no
        sentence."""
        posted, asked = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[CHANNEL_ROW, {"item_type": "table", "item_id": "invoices"}],
            policied=POLICIED,
        )
        assert len(posted) == 1
        assert asked == [{"knowledge": [], "table_ids": ["invoices"]}]

    def test_a_legacy_agent_with_no_rows_at_all_falls_back_to_the_column(self, notify):
        """No rows means the agent predates the builder mirroring its declaration
        into `agent_scope` — not that its scope was cleared."""
        posted, asked = notify({"id": "a1", "knowledge": '["pkg_1"]'}, scope_rows=[], policied=POLICIED)
        assert len(posted) == 1
        assert asked == [{"knowledge": ["pkg_1"], "table_ids": []}]

    def test_a_failed_scope_read_falls_back_to_the_column_rather_than_going_silent(self, notify):
        posted, asked = notify(
            {"id": "a1", "knowledge": '["pkg_1"]'},
            scope_rows=[],
            policied=POLICIED,
            scope_read_fails=True,
        )
        assert len(posted) == 1
        assert asked == [{"knowledge": ["pkg_1"], "table_ids": []}]

    def test_an_agent_with_no_scope_anywhere_posts_nothing(self, notify):
        posted, asked = notify({"id": "a1", "knowledge": None}, scope_rows=[], policied=POLICIED)
        assert posted == []
        assert asked == [], "nothing to disclose must not cost a diagnosis"

    def test_a_scope_with_no_policied_table_posts_nothing(self, notify):
        posted, _asked = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[CHANNEL_ROW, {"item_type": "data_package", "item_id": "pkg_1"}],
            policied=[],
        )
        assert posted == []

    def test_a_plugin_only_scope_is_not_knowledge(self, notify):
        """`_KNOWLEDGE_ITEM_TYPES` is the three data kinds; a plugin row is not
        one, and reading it as knowledge would ask for a policy disclosure on
        a plugin id."""
        posted, asked = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[CHANNEL_ROW, {"item_type": "plugin", "item_id": "plg_1"}],
            policied=POLICIED,
        )
        assert posted == []
        assert asked == []


REGISTRY = (
    {"id": "invoices", "access_policy_sql": "SELECT 1"},
    {"id": "orders", "access_policy_sql": None},
    {"id": "payroll", "access_policy_sql": "SELECT 2"},
)


class TestAPassthroughAgentIsDisclosedAgainstItsOwnersReach:
    """`tables_mode: all` — the runtime hands the agent every table its owner
    reaches and the scope rows narrow nothing on the table axis, so the set
    to disclose is the owner's reach. Reading only the rows here left an
    agent with selected plugins and `all` tables posting nothing."""

    def test_every_policied_table_the_owner_reaches_is_disclosed(self, notify):
        _posted, asked = notify(
            {"id": "a1", "knowledge": None, "tables_mode": "all"},
            scope_rows=[CHANNEL_ROW, {"item_type": "plugin", "item_id": "plg_1"}],
            policied=POLICIED,
            registry=REGISTRY,
            owner_reach=["invoices", "orders"],
        )
        assert asked == [{"knowledge": [], "table_ids": ["invoices"]}]

    def test_a_policied_table_outside_the_owners_reach_is_not(self, notify):
        posted, asked = notify(
            {"id": "a1", "knowledge": None, "tables_mode": "all"},
            scope_rows=[CHANNEL_ROW],
            policied=POLICIED,
            registry=REGISTRY,
            owner_reach=["orders"],
        )
        assert asked == [], "nothing in reach carries a policy, so nothing is diagnosed"
        assert posted == []

    def test_an_admin_owner_reaches_every_policied_table(self, notify):
        _posted, asked = notify(
            {"id": "a1", "knowledge": None, "tables_mode": "all"},
            scope_rows=[CHANNEL_ROW],
            policied=POLICIED,
            registry=REGISTRY,
            owner_reach=None,
        )
        assert asked == [{"knowledge": [], "table_ids": ["invoices", "payroll"]}]

    def test_a_selected_agent_ignores_the_owners_wider_reach(self, notify):
        """The rows ARE the table authority for a selected agent; the owner
        reaching `payroll` too says nothing about what this agent may open."""
        _posted, asked = notify(
            {"id": "a1", "knowledge": None, "tables_mode": "selected"},
            scope_rows=[CHANNEL_ROW, {"item_type": "data_package", "item_id": "pkg_1"}],
            policied=POLICIED,
            registry=REGISTRY,
            owner_reach=None,
        )
        assert asked == [{"knowledge": ["pkg_1"], "table_ids": []}]
