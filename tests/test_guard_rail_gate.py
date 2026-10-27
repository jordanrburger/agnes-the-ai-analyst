from __future__ import annotations

from types import SimpleNamespace

from src.chat_channels import guard_rail_gate as gate


def _harness(contributor: str, tables: set[str], created_at: int, names: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(
        kind="harness",
        tables=frozenset(tables),
        collections=frozenset(),
        contribution={"contributed_by_user_id": contributor, "created_at": created_at},
        names=names,
    )


def test_relation_names_reduce_qualified_references_and_refuse_what_the_parser_refuses():
    assert gate.relation_names("select * from main.orders join memory.main.Customers c on 1=1") == {
        "orders",
        "customers",
    }
    assert gate.relation_names("select 1; drop table orders") is None


def test_lenders_for_query_picks_the_asker_first_then_the_earliest_member_per_table(monkeypatch):
    names = {"t_orders": "orders", "t_customers": "customers"}
    monkeypatch.setattr(gate.cc, "_table_name", lambda t: names.get(t, t))
    asker = _harness("asker", {"t_orders"}, 3, names)
    early = _harness("early", {"t_orders", "t_customers"}, 1, names)
    late = _harness("late", {"t_customers"}, 2, names)
    ctx = SimpleNamespace(usable=lambda: [late, early, asker])

    chosen = gate.lenders_for_query(ctx, "select * from main.orders o join customers c on 1=1", "asker")

    assert [r.contribution["contributed_by_user_id"] for r in chosen] == ["asker", "early"]
    assert gate.lenders_for_query(ctx, "select 1; select 2", "asker") is None


def test_own_harness_in_own_member_session_skips_the_decision_function(monkeypatch):
    import src.repositories as repos

    threads = {"th-ana": {"id": "th-ana", "member_session_user_id": "u-ana"}, "th-main": {"id": "th-main"}}
    monkeypatch.setattr(repos, "chat_channel_repo", lambda: SimpleNamespace(get_thread=lambda tid: threads.get(tid)))
    monkeypatch.setattr(gate, "classify", lambda request: (_ for _ in ()).throw(AssertionError("classifier called")))
    monkeypatch.setattr(gate, "applies", lambda r, channel: True)
    r = SimpleNamespace(
        contribution={"id": "c1", "contributed_by_user_id": "u-ana"}, guard_rails=[], contributor_name="Ana"
    )
    own = SimpleNamespace(actor_user_id="u-ana", thread_id="th-ana", turn_id=None)

    verdict = gate.decide(
        r,
        channel={"id": "ch1"},
        principal=own,
        tool="calendar_cancel_event",
        arguments={},
        description="",
        mutating=True,
        how="tool",
    )

    assert verdict is not None and verdict.decision == "allow" and verdict.engine == gate.ENGINE_OWN_SESSION
    assert not gate.own_member_session(SimpleNamespace(actor_user_id="u-ana", thread_id="th-main"), "u-ana")
    assert not gate.own_member_session(SimpleNamespace(actor_user_id="u-petr", thread_id="th-ana"), "u-ana")


def test_exact_precedent_keys_on_tool_id_arguments_and_rails_and_binds_mutating_allows_to_the_asker():
    rails = "My GitHub only for issues about the offsite."
    args = {"owner": "keboola", "repo": "agnes", "title": "x"}
    precedents = [
        {
            "key": "tool-1",
            "decision": "allow",
            "arguments_hash": gate.arguments_hash(args),
            "rails_hash": gate.rails_hash(rails),
            "asker_user_id": "u-petr",
        }
    ]
    digest = gate.arguments_hash(args)
    rails_digest = gate.rails_hash(rails)

    assert gate._exact_precedent(precedents, "tool-1", digest, rails_digest, mutating=True, asker_user_id="u-petr")
    assert (
        gate._exact_precedent(precedents, "tool-1", digest, rails_digest, mutating=True, asker_user_id="u-ana") is None
    )
    assert gate._exact_precedent(precedents, "tool-1", digest, rails_digest, mutating=False, asker_user_id="u-ana")
    assert (
        gate._exact_precedent(precedents, "tool-2", digest, rails_digest, mutating=False, asker_user_id="u-petr")
        is None
    )
    assert (
        gate._exact_precedent(
            precedents,
            "tool-1",
            digest,
            gate.rails_hash(rails + " Nothing else."),
            mutating=False,
            asker_user_id="u-petr",
        )
        is None
    )
    assert gate.arguments_hash({"owner": "keboola", "repo": "agnes", "title": "x" * 20000}) != digest
    refused_by_classifier = [
        {
            "key": "tool-1",
            "decision": "refuse",
            "arguments_hash": digest,
            "rails_hash": rails_digest,
            "decided_by": gate.DECIDED_BY_CLASSIFIER,
            "asking_message": "Cancel the event e1",
        }
    ]
    assert gate._exact_precedent(
        refused_by_classifier,
        "tool-1",
        digest,
        rails_digest,
        mutating=True,
        asker_user_id="u-ana",
        asking_message="Cancel the event e1",
    )
    assert (
        gate._exact_precedent(
            refused_by_classifier,
            "tool-1",
            digest,
            rails_digest,
            mutating=True,
            asker_user_id="u-ana",
            asking_message="Cancel the check event e1 this session created",
        )
        is None
    )
