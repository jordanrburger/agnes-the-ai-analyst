"""The Slack disclosure notice has to see the scope the runtime enforces.

A thread answered by a channel-bound agent gets one line telling people the
answer used the AGENT OWNER's data access rather than their own, when any
table in the agent's reach carries an access policy
(`_notify_policied_scope` in `services/slack_bot/events.py`).

It read the agent's `knowledge` JSON column, and the two writers disagree
about where a scope lives: the builder writes that column; `/api/v1/agents`
and `agnes agent scope set` write `agent_scope` rows and never touch it
(`_hydrate_builder_axes`' own docstring). `agent_for_scope_item` hands back
the row as stored, so for a governance-created agent the column was empty, the
function returned early, and the notice was silently dropped — for exactly the
agents an administrator set up deliberately.

Found by an adversarial review of PR #2389 as a sibling of the chat landing's
own version of this bug.
"""

from __future__ import annotations

import asyncio

import pytest


@pytest.fixture
def notify(monkeypatch):
    """Run `_notify_policied_scope` and report what it posted."""
    import services.slack_bot.events as events

    def run(agent_row, *, scope_rows, policied):
        posted: list = []

        async def _reply(channel, thread_ts, text, **kw):
            posted.append(text)

        class _Agents:
            def get_scope(self, agent_id):
                return list(scope_rows)

        import src.repositories as repos

        monkeypatch.setattr(events, "send_thread_reply", _reply)
        monkeypatch.setattr(repos, "agents_repo", lambda: _Agents())
        # `app/api/agents_builder_shared` binds `agents_repo` at module level,
        # so the hydrator reads it from THERE — patching the factory alone
        # leaves the real repo in place (see the note in
        # tests/test_chat_landing_states.py's fixture).
        import app.api.agents_builder_shared as shared

        monkeypatch.setattr(shared, "agents_repo", lambda: _Agents())

        import app.services.agent_ingredients as ingredients

        monkeypatch.setattr(
            ingredients, "policy_disclosure_for_knowledge", lambda k, owner: list(policied)
        )
        asyncio.run(
            events._notify_policied_scope("C1", "1.0", agent_row, {"id": "u1"})
        )
        return posted

    return run


POLICIED = [{"table_id": "t1", "name": "invoices"}]


class TestWhereTheScopeIsRead:
    def test_a_builder_written_scope_still_posts_the_notice(self, notify):
        posted = notify({"id": "a1", "knowledge": '["pkg_1"]'}, scope_rows=[], policied=POLICIED)
        assert len(posted) == 1
        assert "invoices" in posted[0]

    def test_a_governance_written_scope_posts_it_too(self, notify):
        """The bug: `knowledge` is empty and the scope lives in `agent_scope`."""
        posted = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[{"item_type": "data_package", "item_id": "pkg_1"}],
            policied=POLICIED,
        )
        assert len(posted) == 1, "the disclosure notice was dropped for a governance-scoped agent"
        assert "invoices" in posted[0]

    def test_an_agent_with_no_scope_anywhere_posts_nothing(self, notify):
        posted = notify({"id": "a1", "knowledge": None}, scope_rows=[], policied=POLICIED)
        assert posted == []

    def test_a_scope_with_no_policied_table_posts_nothing(self, notify):
        posted = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[{"item_type": "data_package", "item_id": "pkg_1"}],
            policied=[],
        )
        assert posted == []

    def test_a_plugin_only_scope_is_not_knowledge(self, notify):
        """`_KNOWLEDGE_ITEM_TYPES` is the three data kinds; a plugin row is not
        one, and hydrating it into `knowledge` would ask for a policy
        disclosure on a plugin id."""
        posted = notify(
            {"id": "a1", "knowledge": None},
            scope_rows=[{"item_type": "plugin", "item_id": "plg_1"}],
            policied=POLICIED,
        )
        assert posted == []
