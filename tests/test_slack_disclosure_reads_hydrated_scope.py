"""The Slack disclosure notice has to see the scope the runtime enforces.

A thread answered by a channel-bound agent gets one line telling people the
answer used the AGENT OWNER's data access rather than their own, when any
table in the agent's reach carries an access policy
(`_notify_policied_scope` in `services/slack_bot/events.py`).

It used to read the agent's `knowledge` JSON column. The builder writes that
column; `/api/v1/agents` and `agnes agent scope set` write `agent_scope` rows
only, and `PUT /scope` replaces the rows without touching the column — so the
column was empty for every governance-created agent (the notice was silently
dropped for exactly the agents an administrator set up deliberately) and
stale for a builder-created agent later rescoped through governance.

The broker fences a routed thread with `resolve_agent_authority(agent)`, so
the notice now reads that resolver's TABLE set and nothing else: selected rows
expanded against their granters, `tables_mode: all` as the owner's explicit
grants with no admin short-circuit. Every rule about where a scope lives is
the resolver's business, not this notice's.

Found by an adversarial review of PR #2389 as a sibling of the chat landing's
own version of this bug.
"""

from __future__ import annotations

import asyncio

import pytest

REGISTRY = (
    {"id": "invoices", "name": "invoices", "access_policy_sql": "SELECT 1"},
    {"id": "orders", "name": "orders", "access_policy_sql": None},
    {"id": "payroll", "name": "payroll", "access_policy_sql": "SELECT 2"},
)


@pytest.fixture
def notify(monkeypatch):
    """Run `_notify_policied_scope` against a resolved TABLE authority and
    report what it posted."""
    from services.slack_bot import events

    def run(agent_row, *, reach, registry=REGISTRY, authority_fails=False):
        posted: list = []

        async def _reply(channel, thread_ts, text, **kw):
            posted.append(text)

        def _authority(agent_id, conn=None):
            if authority_fails:
                raise RuntimeError("scope store is down")
            assert agent_id == agent_row["id"]
            return {"table": frozenset(reach)} if reach else {}

        class _Registry:
            def list_all(self):
                return [dict(r) for r in registry]

        import src.agent_scope_intersection as authority
        import src.repositories as repos

        monkeypatch.setattr(events, "send_thread_reply", _reply)
        monkeypatch.setattr(authority, "resolve_agent_authority", _authority)
        monkeypatch.setattr(repos, "table_registry_repo", lambda: _Registry())
        asyncio.run(events._notify_policied_scope("C1", "1.0", agent_row, {"id": "u1"}))
        return posted

    return run


class TestTheNoticeReadsTheRuntimesAuthority:
    def test_a_policied_table_in_the_agents_reach_is_disclosed(self, notify):
        posted = notify({"id": "a1", "knowledge": None}, reach={"invoices", "orders"})
        assert len(posted) == 1
        assert "invoices" in posted[0]
        assert "orders" not in posted[0], "an unpolicied table has nothing to disclose"

    def test_the_column_is_never_consulted(self, notify):
        """A builder-created agent rescoped through `PUT /scope`: the column
        still says `pkg_old`, the runtime enforces `payroll`. The notice must
        follow the runtime — asking about the column would disclose a table
        the answer never touches and miss the one it does."""
        posted = notify({"id": "a1", "knowledge": '["pkg_old"]'}, reach={"payroll"})
        assert len(posted) == 1
        assert "payroll" in posted[0]

    def test_an_agent_that_reaches_nothing_posts_nothing(self, notify):
        """A governance-created agent with no data rows, or an admin's
        `tables_mode: all` agent with no explicit grants (SR-1: never the
        short-circuit) — either way the runtime hands it no table."""
        assert notify({"id": "a1", "knowledge": '["pkg_1"]'}, reach=set()) == []

    def test_a_reach_with_no_policied_table_posts_nothing(self, notify):
        assert notify({"id": "a1", "knowledge": None}, reach={"orders"}) == []

    def test_a_policied_table_outside_the_reach_is_not_disclosed(self, notify):
        posted = notify({"id": "a1", "knowledge": None}, reach={"invoices"})
        assert len(posted) == 1
        assert "payroll" not in posted[0], "payroll is policied but out of this agent's reach"

    def test_a_failed_authority_read_never_fails_the_turn(self, notify):
        assert notify({"id": "a1", "knowledge": None}, reach={"invoices"}, authority_fails=True) == []
