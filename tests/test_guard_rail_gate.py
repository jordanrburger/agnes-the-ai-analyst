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
        tool="calendar_freebusy",
        arguments={},
        description="",
        mutating=False,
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


def test_classifier_allow_is_stored_and_reused_for_the_same_asker_and_message_only(monkeypatch):
    import src.repositories as repos
    from src.chat_channels.guard_rail_classifier import Decision

    stored: list[dict] = []
    calls: list[object] = []

    class Repo:
        def list_questions(self, channel_id, *, stored_allows=False, **kwargs):
            return [
                q for q in stored if stored_allows == (q["request"].get("decided_by") == gate.DECIDED_BY_STORED_ALLOW)
            ]

        def create_question(self, **kwargs):
            row = {"id": f"gq_{len(stored)}", "status": kwargs["status"], "asker_user_id": kwargs["asker_user_id"]}
            stored.append({**row, "request": kwargs["request"]})
            return row

    def classify(request):
        calls.append(request)
        return Decision(decision="allow", reason="fits the goal", proposal=None, engine="llm", duration_ms=1)

    asking = {"message": "list the repos"}
    monkeypatch.setattr(gate.cc, "_repo", lambda: Repo())
    monkeypatch.setattr(gate, "classify", classify)
    monkeypatch.setattr(gate, "applies", lambda r, channel: True)
    monkeypatch.setattr(gate, "_asking", lambda principal: ("Petr", asking["message"]))
    r = SimpleNamespace(
        id="c1",
        contribution={"id": "c1", "contributed_by_user_id": "u-ana"},
        guard_rails=[],
        contributor_name="Ana",
    )
    monkeypatch.setattr(gate.cc, "rails_text", lambda r: "My GitHub for this report.")
    monkeypatch.setattr(repos, "chat_channel_repo", lambda: SimpleNamespace())
    petr = SimpleNamespace(actor_user_id="u-petr", thread_id=None, turn_id="t1")

    def decide(principal):
        return gate.decide(
            r,
            channel={"id": "ch1", "name": "Report"},
            principal=principal,
            tool="search_repositories",
            arguments={"q": "x"},
            description="",
            mutating=False,
            how="tool",
        )

    first = decide(petr)
    second = decide(petr)

    assert first.engine == "llm" and second.engine == gate.ENGINE_STORED_ALLOW and len(calls) == 1
    assert "before in this session" in second.reason
    assert len(stored) == 1 and stored[0]["request"]["decided_by"] == gate.DECIDED_BY_STORED_ALLOW
    decide(SimpleNamespace(actor_user_id="u-radek", thread_id=None, turn_id="t2"))
    asking["message"] = "something else"
    decide(petr)
    assert len(calls) == 3


def test_when_the_judge_cannot_answer_only_a_read_inside_the_lent_scope_passes(monkeypatch):
    from src.chat_channels.guard_rail_classifier import ClassifierUnavailable

    def unavailable(request):
        raise ClassifierUnavailable("llm_failed", engine="llm")

    monkeypatch.setattr(gate, "classify", unavailable)
    monkeypatch.setattr(gate, "applies", lambda r, channel: True)
    monkeypatch.setattr(gate, "_precedents", lambda channel_id, lender_id: [])
    monkeypatch.setattr(gate, "_stored_allows", lambda channel_id, lender_id: [])
    monkeypatch.setattr(gate, "_asking", lambda principal: ("Petr", "how are the accounts doing"))
    monkeypatch.setattr(gate.cc, "rails_text", lambda r: "My CRM only for this report.")
    r = SimpleNamespace(
        id="c1",
        contribution={
            "id": "c1",
            "contributed_by_user_id": "u-ana",
            "options": {"scope": {"connections": ["src-crm"], "data": False, "skills": False}},
        },
        tools=[{"tool_id": "src-crm:list_accounts", "original_name": "list_accounts", "exposed_name": "list_accounts"}],
        guard_rails=[],
        contributor_name="Ana",
    )
    petr = SimpleNamespace(actor_user_id="u-petr", thread_id=None, turn_id="t1")

    def decide(tool: str, *, how: str, mutating: bool = False):
        return gate.decide(
            r,
            channel={"id": "ch1", "name": "Report"},
            principal=petr,
            tool=tool,
            arguments={},
            description="",
            mutating=mutating,
            how=how,
        )

    allowed = decide("list_accounts", how="tool:list_accounts")
    assert allowed is not None and allowed.decision == "allow" and allowed.engine == gate.ENGINE_FALLBACK

    for tool, how, mutating, code, engine in (
        ("query", "data:query", False, gate.CODE_UNAVAILABLE, "llm"),
        ("export_accounts", "tool:export_accounts", False, gate.CODE_UNAVAILABLE, "llm"),
        ("list_accounts", "tool:list_accounts", True, gate.CODE_REFUSED, gate.ENGINE_RULE),
        ("delete_account", "tool:delete_account", False, gate.CODE_REFUSED, gate.ENGINE_RULE),
    ):
        try:
            decide(tool, how=how, mutating=mutating)
        except gate.GateRefused as refused:
            assert (refused.status, refused.code, refused.verdict.engine) == (403, code, engine)
        else:
            raise AssertionError(f"{tool} went ahead while the judge was unavailable")
