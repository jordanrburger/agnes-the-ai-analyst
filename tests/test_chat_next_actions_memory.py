"""``follow_ups_for_turn`` — the serving rule (spec 2026-09-16 §2.3), with the
repo, the grants and the reach injected."""

from __future__ import annotations

from datetime import UTC, datetime

from app.chat.next_actions_memory import follow_ups_for_turn
from app.chat.types import ChatMessage

ANSWER = (
    "Revenue by country.\n\n```next_actions\n- Compare margin by country\n- Chart the trend\n```\n\n"
    "```sources\ntable: fin_revenue\nmetric: revenue/mrr\nassumption: EUR | origin: user | why: you asked in EUR\n```\n"
)


def _msg(content=ANSWER):
    return ChatMessage(
        id="m1",
        session_id="s1",
        role="assistant",
        content=content,
        tool_calls=None,
        tokens_in=None,
        tokens_out=None,
        model=None,
        created_at=datetime.now(UTC),
        turn_id="t1",
    )


class _Session:
    user_email = "a@x"
    agent_id = None


class _Repo:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def match(self, refs, *, user_groups, granted_domains, limit, offset=0):
        self.calls.append(
            {
                "refs": refs,
                "user_groups": user_groups,
                "granted_domains": granted_domains,
                "limit": limit,
                "offset": offset,
            }
        )
        return list(self.rows)[offset : offset + limit]


def _row(text, applies_to, item_id="km_1", domains=("Finance",)):
    return {
        "text": text,
        "applies_to": applies_to,
        "item_id": item_id,
        "item_title": "T",
        "domains": list(domains),
        "overlap": 1,
    }


def test_returns_the_best_follow_up_with_provenance_and_passes_refs_and_grants():
    repo = _Repo([_row("Compare with margin table", ["table:fin_revenue"])])
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={"id": "u1"},
        conn=None,
        repo=repo,
        scope_resolver=lambda user, session: (["group:finance"], ["dom1"]),
        reach_resolver=lambda user, conn: {"fin_revenue"},
    )
    assert got == [
        {
            "text": "Compare with margin table",
            "item_id": "km_1",
            "item_title": "T",
            "domains": ["Finance"],
            "applies_to": ["table:fin_revenue"],
        }
    ]
    assert repo.calls[0]["refs"] == ["table:fin_revenue", "metric:revenue/mrr"], "assumptions are not refs"
    assert repo.calls[0]["user_groups"] == ["group:finance"] and repo.calls[0]["granted_domains"] == ["dom1"]


def test_no_sources_block_offers_nothing_without_touching_the_repo():
    repo = _Repo([_row("x", ["table:fin_revenue"])])
    assert (
        follow_ups_for_turn(
            message=_msg("Hello."),
            session=_Session(),
            user={},
            conn=None,
            repo=repo,
            scope_resolver=lambda u, s: (None, None),
            reach_resolver=lambda u, c: None,
        )
        == []
    )
    assert repo.calls == []


def test_a_repeat_of_the_models_own_chip_is_dropped():
    repo = _Repo(
        [
            _row("Compare margin by country!", ["table:fin_revenue"]),
            _row("Something else", ["table:fin_revenue"], item_id="km_2"),
        ]
    )
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: None,
    )
    assert [g["item_id"] for g in got] == ["km_2"]


def test_a_follow_up_naming_an_unreachable_table_is_withheld():
    repo = _Repo(
        [
            _row("Join margin", ["table:fin_revenue", "table:fin_margin"]),
            _row("Trend", ["metric:revenue/mrr"], item_id="km_2"),
        ]
    )
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: {"fin_revenue"},
    )
    assert [g["item_id"] for g in got] == ["km_2"]
    # "could not tell" (None) gates nothing, as on the landing.
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: None,
    )
    assert [g["item_id"] for g in got] == ["km_1"]


def test_a_failed_scope_read_fails_closed():
    repo = _Repo([_row("x", ["table:fin_revenue"])])
    assert (
        follow_ups_for_turn(
            message=_msg(),
            session=_Session(),
            user={},
            conn=None,
            repo=repo,
            scope_resolver=lambda u, s: None,
            reach_resolver=lambda u, c: None,
        )
        == []
    )


def test_limit_caps_the_result():
    repo = _Repo([_row("A", ["table:fin_revenue"]), _row("B", ["table:fin_revenue"], item_id="km_2")])
    assert (
        len(
            follow_ups_for_turn(
                message=_msg(),
                session=_Session(),
                user={},
                conn=None,
                repo=repo,
                limit=1,
                scope_resolver=lambda u, s: (None, None),
                reach_resolver=lambda u, c: None,
            )
        )
        == 1
    )


def test_agent_scope_narrows_the_domains(monkeypatch):
    from app.chat import next_actions_memory as mod

    class _Agents:
        def get_by_id(self, agent_id):
            return {"id": agent_id, "memory_mode": "selected"}

        def get_scope(self, agent_id):  # pragma: no cover - must not be consulted
            raise AssertionError("raw scope rows must not decide authority; resolve_agent_authority does")

    monkeypatch.setattr(mod, "agents_repo", lambda: _Agents())
    # The agent's resolved authority (each row against its granter): dom_a only.
    monkeypatch.setattr(mod, "resolve_agent_authority", lambda agent_id: {"memory_domain": frozenset({"dom_a"})})
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (["group:x"], ["dom_a", "dom_b"]))

    class _S(_Session):
        agent_id = "ag1"

    assert mod.default_scope_resolver({"id": "u"}, _S()) == (["group:x"], ["dom_a"])
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (None, None))
    assert mod.default_scope_resolver({"id": "u"}, _S()) == ([], ["dom_a"]), (
        "an admin owner still only reaches the agent's domains"
    )


def test_a_shared_agents_authority_is_the_agents_not_the_callers(monkeypatch):
    """A session can run someone else's shared agent. The memory reach is the
    AGENT's resolved authority ANDed with the caller's own grants — a caller
    grant the agent never had does not open a domain, and an agent with no
    resolved authority (deleted, granter lost access) serves nothing."""
    from app.chat import next_actions_memory as mod

    class _Agents:
        def get_by_id(self, agent_id):
            return {"id": agent_id, "memory_mode": "selected"}

    class _S(_Session):
        agent_id = "shared"

    monkeypatch.setattr(mod, "agents_repo", lambda: _Agents())
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (["group:x"], ["dom_a", "dom_b"]))
    monkeypatch.setattr(mod, "resolve_agent_authority", lambda agent_id: {"memory_domain": frozenset({"dom_c"})})
    assert mod.default_scope_resolver({"id": "u"}, _S()) == (["group:x"], [])
    monkeypatch.setattr(mod, "resolve_agent_authority", lambda agent_id: {})
    assert mod.default_scope_resolver({"id": "u"}, _S()) == (["group:x"], [])
    monkeypatch.setattr(
        mod, "resolve_agent_authority", lambda agent_id: {"memory_domain": frozenset({"dom_b", "dom_z"})}
    )
    assert mod.default_scope_resolver({"id": "u"}, _S()) == (["group:x"], ["dom_b"])


def test_a_deleted_agent_fails_closed(monkeypatch):
    from app.chat import next_actions_memory as mod

    class _Agents:
        def get_by_id(self, agent_id):
            return {"id": agent_id, "memory_mode": "selected", "deleted_at": "2026-09-01T00:00:00+00:00"}

    class _S(_Session):
        agent_id = "gone"

    monkeypatch.setattr(mod, "agents_repo", lambda: _Agents())
    monkeypatch.setattr(mod, "_resolve_knowledge_grants", lambda user: (["group:x"], ["dom_a"]))
    assert mod.default_scope_resolver({"id": "u"}, _S()) is None


def test_the_walk_continues_past_a_full_page_of_rejected_leaders():
    """Ranking knows confidence and overlap, not the caller's reach: when the
    ten best follow-ups all name a table this reader cannot query, the
    eleventh — a metric-only prompt — must still be offered."""
    leaders = [_row(f"Join margin {i}", ["table:fin_margin"], item_id=f"km_lead{i}") for i in range(10)]
    repo = _Repo(leaders + [_row("Trend", ["metric:revenue/mrr"], item_id="km_11")])
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: {"fin_revenue"},
    )
    assert [g["item_id"] for g in got] == ["km_11"]
    assert [c["offset"] for c in repo.calls] == [0, 10], "page two was fetched with an offset, not re-read"


def test_the_walk_is_bounded():
    from app.chat import next_actions_memory as mod

    repo = _Repo([_row(f"Join {i}", ["table:fin_margin"], item_id=f"km_{i}") for i in range(200)])
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: {"fin_revenue"},
    )
    assert got == []
    assert max(c["offset"] for c in repo.calls) < mod._CANDIDATE_MAX


def test_a_scoped_agents_table_authority_narrows_the_reach():
    """The reader can query finance_detail, but the session's selected agent
    only finance_summary: a follow-up naming finance_detail is withheld, one
    naming finance_summary is offered."""
    repo = _Repo(
        [
            _row("Deep dive", ["table:finance_detail"], item_id="km_detail"),
            _row("Summary trend", ["table:finance_summary"], item_id="km_summary"),
        ]
    )

    class _AgentSession(_Session):
        agent_id = "ag1"

    got = follow_ups_for_turn(
        message=_msg(),
        session=_AgentSession(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: {"finance_detail", "finance_summary", "fin_revenue"},
        agent_tables_resolver=lambda s: frozenset({"finance_summary", "fin_revenue"}),
        limit=2,
    )
    assert [g["item_id"] for g in got] == ["km_summary"]
    # No agent on the session: the reader's own reach decides, as before.
    got = follow_ups_for_turn(
        message=_msg(),
        session=_Session(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: {"finance_detail", "finance_summary"},
        agent_tables_resolver=lambda s: None,
        limit=2,
    )
    assert [g["item_id"] for g in got] == ["km_detail", "km_summary"]
    # Reader reach unknown + an agent: the agent's set alone decides.
    got = follow_ups_for_turn(
        message=_msg(),
        session=_AgentSession(),
        user={},
        conn=None,
        repo=repo,
        scope_resolver=lambda u, s: (None, None),
        reach_resolver=lambda u, c: None,
        agent_tables_resolver=lambda s: frozenset({"finance_summary"}),
        limit=2,
    )
    assert [g["item_id"] for g in got] == ["km_summary"]


def test_default_agent_tables_resolver_reads_the_agents_authority(monkeypatch):
    from app.chat import next_actions_memory as mod

    monkeypatch.setattr(mod, "resolve_agent_authority", lambda agent_id: {"table": frozenset({"t1"})})

    class _S(_Session):
        agent_id = "ag1"

    assert mod.default_agent_tables_resolver(_S()) == frozenset({"t1"})
    assert mod.default_agent_tables_resolver(_Session()) is None
    monkeypatch.setattr(mod, "resolve_agent_authority", lambda agent_id: {})
    assert mod.default_agent_tables_resolver(_S()) == frozenset(), "no table authority = no table follow-ups"
