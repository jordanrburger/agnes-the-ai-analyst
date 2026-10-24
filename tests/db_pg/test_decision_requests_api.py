from __future__ import annotations

from datetime import UTC, datetime

import pytest

from tests.db_pg.test_company_decisions_api import decision_world

pytestmark = pytest.mark.pg_only

BASE = "/api/decision-requests"


@pytest.fixture
def env(monkeypatch, seeded_app_both):
    return decision_world(monkeypatch, seeded_app_both)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _knowledge_missing(subject: str, user: str, thread: str) -> None:
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    memory_signals_repo().replace_for_conversation(
        source="chat",
        thread_id=thread,
        conversation_end=datetime(2026, 10, 1, tzinfo=UTC),
        prompt_version=SIGNALS_PROMPT_VERSION,
        rows=[
            {
                "signal_ordinal": 0,
                "user_id": user,
                "signal_kind": "knowledge_missing",
                "subject": subject,
                "statement": "",
                "evidence_quote": subject,
                "evidence_turn_ids": [1],
                "audience_hint": "org-wide",
                "entities": [],
                "pii_findings": [],
                "model": "m",
            }
        ],
    )


def _open_count() -> int:
    from src.corporate_memory.open_questions import count_open_questions

    return count_open_questions()


def _inbox_kinds(user_id: str) -> list[str]:
    from src.repositories import notifications_inbox_repo

    return [row["kind"] for row in notifications_inbox_repo().list_for_user(user_id, limit=50)]


def test_an_open_question_becomes_a_request_its_owner_decides(env):
    client, tokens, finance = env
    _knowledge_missing("Which class do we book for short flights?", "reader1", "t1")
    _knowledge_missing("Which class do we book for short flights?", "owner1", "t3")
    _knowledge_missing("Is business class allowed on a short hop?", "reader1", "t2")
    questions = client.get("/api/memory/open-questions", headers=_h(tokens["admin"])).json()["questions"]
    merged = client.post(
        "/api/memory/open-questions/merge",
        json={"question_ids": [q["question_id"] for q in questions]},
        headers=_h(tokens["admin"]),
    )
    assert merged.status_code == 200, merged.text
    assert len(merged.json()["wordings"]) == 2
    question_id = merged.json()["question_id"]
    before = _open_count()

    filed = client.post(BASE, json={"open_question_id": question_id, "domain_id": finance}, headers=_h(tokens["admin"]))
    assert filed.status_code == 201, filed.text
    assert filed.json()["outcome"] == "created"
    request = filed.json()["request"]
    assert request["question"] == "Which class do we book for short flights?"
    assert request["origin"] == "open_question" and request["unowned"] is False
    assert "decision_request_routed" in _inbox_kinds("owner1")

    again = client.post(
        BASE, json={"question": "  which class do we book for SHORT flights?"}, headers=_h(tokens["reader"])
    )
    assert again.json()["outcome"] == "voted" and again.json()["request"]["id"] == request["id"]
    assert again.json()["request"]["votes"] == 2

    decided = client.post(
        f"{BASE}/{request['id']}/decision",
        json={"title": "Travel class", "statement": "Economy class for flights under 6 hours."},
        headers=_h(tokens["owner"]),
    )
    assert decided.status_code == 200, decided.text
    body = decided.json()
    assert body["decision_status"] == "active" and body["request"]["status"] == "decided"
    decision = client.get(f"/api/decisions/{body['decision_id']}", headers=_h(tokens["reader"])).json()
    assert decision["request_id"] == request["id"]
    assert {"type": "open_question", "id": question_id} in decision["source_refs"]

    listed = client.get(
        "/api/memory/open-questions", params={"include_decided": True}, headers=_h(tokens["admin"])
    ).json()["questions"]
    assert [(q["status"], q["decision_id"], q["decision_title"]) for q in listed] == [
        ("decided", body["decision_id"], "Travel class")
    ]
    assert [v["status"] for v in listed[0]["wordings"]] == ["decided", "decided"]
    assert _open_count() == before - 1
    assert "decision_request_resolved" in _inbox_kinds("reader1")


def test_an_agent_files_only_a_draft_that_no_owner_sees_until_its_person_confirms(env):
    client, tokens, finance = env
    drafted = client.post(
        BASE, json={"question": "May we pay suppliers early?", "domain_id": finance}, headers=_h(tokens["owner_agent"])
    )
    assert drafted.status_code == 201, drafted.text
    assert drafted.json()["outcome"] == "drafted"
    draft_id = drafted.json()["request"]["id"]

    for who in ("head", "admin"):
        assert client.get(f"{BASE}/{draft_id}", headers=_h(tokens[who])).status_code == 404
        routed = client.get(BASE, params={"scope": "routed", "status": "all"}, headers=_h(tokens[who])).json()
        assert draft_id not in [r["id"] for r in routed["items"]]
    assert "decision_request_routed" not in _inbox_kinds("head1")
    for path in ("/confirmation", "/votes", "/decision"):
        body = {"title": "t", "statement": "s"} if path == "/decision" else None
        refused = client.post(f"{BASE}/{draft_id}{path}", json=body, headers=_h(tokens["owner_agent"]))
        assert refused.status_code == 403, (path, refused.text)

    confirmed = client.post(f"{BASE}/{draft_id}/confirmation", headers=_h(tokens["owner"]))
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["request"]["status"] == "open"
    assert client.get(f"{BASE}/{draft_id}", headers=_h(tokens["head"])).status_code == 200
    assert "decision_request_routed" in _inbox_kinds("head1")


def test_a_decision_recorded_for_another_decider_closes_the_request_only_on_confirmation(env):
    client, tokens, finance = env
    request = client.post(
        BASE, json={"question": "Do contractors get laptops?", "domain_id": finance}, headers=_h(tokens["reader"])
    ).json()["request"]
    decided = client.post(
        f"{BASE}/{request['id']}/decision",
        json={
            "title": "Contractor laptops",
            "statement": "Contractors bring their own.",
            "decided_by_user_id": "head1",
        },
        headers=_h(tokens["owner"]),
    ).json()
    assert decided["decision_status"] == "pending"
    assert decided["request"]["status"] == "open"
    assert decided["request"]["pending_decision_id"] == decided["decision_id"]
    declined = client.post(f"{BASE}/{request['id']}/declination", json={"note": "no"}, headers=_h(tokens["owner"]))
    assert declined.status_code == 409

    client.post(f"/api/decisions/{decided['decision_id']}/confirmation", headers=_h(tokens["head"]))
    after = client.get(f"{BASE}/{request['id']}", headers=_h(tokens["reader"])).json()
    assert after["status"] == "decided" and after["decision_id"] == decided["decision_id"]


def test_a_contradicted_memory_item_gets_a_retire_proposal_that_stays_in_review(env, monkeypatch):
    from src.corporate_memory import delivery, review
    from src.corporate_memory.policy import policy_decision
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    config = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 1}
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr(delivery, "get_memory_config", lambda: config)
    client, tokens, finance = env
    note = improvement_proposals_repo().create(
        action="create",
        subject="Flights",
        payload={
            "title": "Flights",
            "statement": "Book business class on any flight.",
            "entities": [],
            "scope": "all",
            "domain_ids": [finance],
            "conflict_item_ids": [],
        },
    )
    item_id = review.decide(note["id"], decision="approve", actor_id="admin1")["item"]["id"]

    recorded = client.post(
        "/api/decisions",
        json={
            "title": "Travel class",
            "statement": "Economy class for flights under 6 hours.",
            "domain_id": finance,
            "contradicted_item_ids": [item_id],
        },
        headers=_h(tokens["owner"]),
    )
    assert recorded.status_code == 201, recorded.text
    proposals = [
        p
        for p in improvement_proposals_repo().list(action="retire", reader=MemoryReader.organisation())
        if p["target_id"] == item_id
    ]
    assert len(proposals) == 1
    assert proposals[0]["payload"]["decision_id"] == recorded.json()["id"]
    assert policy_decision(proposals[0], config) == "review"


def test_a_duplicate_filing_outside_the_domain_adds_a_vote_without_revealing_the_request(env):
    client, tokens, finance = env
    filed = client.post(
        BASE,
        json={"question": "Do we hedge currency?", "context": "Board-only numbers.", "domain_id": finance},
        headers=_h(tokens["owner"]),
    ).json()["request"]
    again = client.post(BASE, json={"question": "do we hedge currency?"}, headers=_h(tokens["outsider"])).json()
    assert again["outcome"] == "voted" and again["request"]["id"] == filed["id"]
    assert again["request"]["context"] is None
    assert client.get(f"{BASE}/{filed['id']}", headers=_h(tokens["outsider"])).status_code == 404


def test_retiring_the_answering_decision_reopens_its_question(env):
    client, tokens, finance = env
    _knowledge_missing("Who approves refunds?", "reader1", "t9")
    question_id = client.get("/api/memory/open-questions", headers=_h(tokens["admin"])).json()["questions"][0][
        "question_id"
    ]
    request = client.post(
        BASE, json={"open_question_id": question_id, "domain_id": finance}, headers=_h(tokens["admin"])
    ).json()["request"]
    decided = client.post(
        f"{BASE}/{request['id']}/decision",
        json={"title": "Refunds", "statement": "Team leads approve refunds."},
        headers=_h(tokens["owner"]),
    ).json()
    client.post(
        f"/api/decisions/{decided['decision_id']}/retirement", json={"reason": "Gone."}, headers=_h(tokens["owner"])
    )
    listed = client.get("/api/memory/open-questions", headers=_h(tokens["admin"])).json()["questions"]
    assert [(q["question_id"], q["status"]) for q in listed] == [(question_id, "open")]


MEMORY_AUTO = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 2}


def _contradiction(
    monkeypatch, author: str, *domains: str, item_scope: str = "all", proposed_domain: str | None = None
) -> tuple[str, str]:
    from src.corporate_memory import delivery, review
    from src.repositories import improvement_proposals_repo

    monkeypatch.setattr(review, "get_memory_config", lambda: MEMORY_AUTO)
    monkeypatch.setattr(delivery, "get_memory_config", lambda: MEMORY_AUTO)
    proposals = improvement_proposals_repo()
    base = {"title": "Flights", "entities": [], "scope": "all", "conflict_item_ids": []}
    note = proposals.create(
        action="create",
        subject="Flights",
        payload={
            **base,
            "scope": item_scope,
            "statement": "Book business class on any flight.",
            "domain_ids": list(domains),
        },
    )
    item_id = review.decide(note["id"], decision="approve", actor_id="admin1")["item"]["id"]
    newer = "Book economy class on flights under 6 hours."
    thread = f"t-{author}"
    conflict = proposals.create(
        action="resolve_conflict",
        subject="Flights",
        target_id=item_id,
        payload={
            **base,
            "statement": newer,
            "domain_ids": [proposed_domain or domains[0]],
            "conflict_aware": True,
            "statement_author": {
                "user_id": author,
                "source": "chat",
                "thread_id": thread,
                "statement": newer.lower(),
            },
        },
        created_by="improvement-agent",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": thread,
                "user_id": author,
                "statement": newer,
                "confirmed_by_user": True,
            }
        ],
        status="verified",
    )
    return item_id, conflict["id"]


def test_a_contradiction_its_owner_taught_applies_with_the_owner_as_decider(env, monkeypatch):
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    client, tokens, finance = env
    item_id, proposal_id = _contradiction(monkeypatch, "owner1", finance)

    applied = auto_apply_if_allowed(proposal_id)

    assert applied is not None
    assert applied["proposal"]["status"] == "applied"
    assert applied["proposal"]["decided_by"] == "owner1"
    assert applied["proposal"]["policy_decision"] == "auto"
    item = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    assert item["statement"] == "Book economy class on flights under 6 hours."


def test_an_owner_contradicting_a_group_scoped_item_waits_for_memory_review(env, monkeypatch):
    from src.company_decisions.memory_conflicts import file_for_proposal
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo, user_groups_repo

    _client, _tokens, finance = env
    readers = next(g for g in user_groups_repo().list_all() if g["name"] == "Finance readers")
    item_id, proposal_id = _contradiction(monkeypatch, "owner1", finance, item_scope=f"group:{readers['id']}")

    assert auto_apply_if_allowed(proposal_id) is None
    assert file_for_proposal(proposal_id) is None
    item = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    assert (item["statement"], item["scope"]) == ("Book business class on any flight.", f"group:{readers['id']}")


def test_an_update_widening_its_group_item_gets_no_decision_request(env, monkeypatch):
    from src.company_decisions.memory_conflicts import file_for_proposal
    from src.corporate_memory import review
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo, user_groups_repo

    _client, _tokens, finance = env
    readers = next(g for g in user_groups_repo().list_all() if g["name"] == "Finance readers")
    everyone_id, _ = _contradiction(monkeypatch, "owner1", finance)
    kept = improvement_proposals_repo().create(
        action="create",
        subject="Hotels",
        payload={
            "title": "Hotels",
            "statement": "Book any hotel.",
            "entities": [],
            "scope": f"group:{readers['id']}",
            "domain_ids": [finance],
            "conflict_item_ids": [],
        },
    )
    group_id = review.decide(kept["id"], decision="approve", actor_id="admin1")["item"]["id"]
    newer = "Book hotels under 150 EUR a night."
    widening = improvement_proposals_repo().create(
        action="update",
        subject="Hotels",
        target_id=group_id,
        payload={
            "title": "Hotels",
            "statement": newer,
            "entities": [],
            "scope": "all",
            "domain_ids": [finance],
            "conflict_item_ids": [everyone_id],
            "conflict_aware": True,
            "statement_author": {"user_id": "owner1", "source": "chat", "thread_id": "t-w", "statement": newer.lower()},
        },
        created_by="improvement-agent",
        evidence=[
            {
                "evidence_kind": "signal",
                "source": "chat",
                "thread_id": "t-w",
                "user_id": "owner1",
                "statement": newer,
                "confirmed_by_user": True,
            }
        ],
        status="verified",
    )

    assert auto_apply_if_allowed(widening["id"]) is None
    assert file_for_proposal(widening["id"]) is None
    item = memory_items_repo().get(group_id, reader=MemoryReader.organisation())
    assert (item["statement"], item["scope"]) == ("Book any hotel.", f"group:{readers['id']}")


def test_an_owner_moving_an_item_into_another_domain_waits_for_a_person(env, monkeypatch):
    from src.corporate_memory.conflict_owner import item_domains
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_domains_repo, memory_items_repo, resource_grants_repo, user_groups_repo

    _client, _tokens, finance = env
    legal = memory_domains_repo().create(
        name="Legal", slug="legal", description=None, icon=None, color=None, created_by="admin1"
    )
    deciders = next(g for g in user_groups_repo().list_all() if g["name"] == "Finance deciders")
    resource_grants_repo().create(deciders["id"], "decision_domain", legal, assigned_by="admin1")
    item_id, proposal_id = _contradiction(monkeypatch, "owner1", finance, proposed_domain=legal)

    assert auto_apply_if_allowed(proposal_id) is None
    item = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    assert item["statement"] == "Book business class on any flight."
    assert item_domains([item_id])[item_id] == [finance]


def test_a_contradiction_from_someone_else_is_disputed_until_its_owner_decides(env, monkeypatch):
    from src.company_decisions.memory_conflicts import file_for_proposal
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo

    client, tokens, finance = env
    item_id, proposal_id = _contradiction(monkeypatch, "reader1", finance)

    assert auto_apply_if_allowed(proposal_id) is None
    request = file_for_proposal(proposal_id)
    assert request["origin"] == "memory_conflict" and request["domain_id"] == finance
    assert [r["statement"] for r in request["readings"]] == [
        "Book economy class on flights under 6 hours.",
        "Book business class on any flight.",
    ]
    assert "decision_request_routed" in _inbox_kinds("owner1")
    received = client.get("/api/memory/received", headers=_h(tokens["reader"])).json()["items"]
    assert [(i["id"], i["disputed"]) for i in received] == [(item_id, True)]
    bundle = client.get("/api/memory/bundle", headers=_h(tokens["reader"])).json()
    assert [i.get("disputed") for i in bundle["approved"]] == [True]

    url = f"{BASE}/{request['id']}/decision"
    answer = {"title": "Travel class", "statement": "Economy class for flights under 6 hours."}
    assert client.post(url, json=answer, headers=_h(tokens["owner"])).status_code == 422
    decided = client.post(
        url, json={"title": "Travel class", "memory_conflict_choice": "new"}, headers=_h(tokens["owner"])
    )

    assert decided.status_code == 200, decided.text
    stored = client.get(f"{BASE}/{request['id']}", headers=_h(tokens["owner"])).json()
    assert stored["status"] == "decided" and stored["decision_id"] == decided.json()["decision_id"]
    decision = client.get(f"/api/decisions/{stored['decision_id']}", headers=_h(tokens["owner"])).json()
    assert decision["statement"] == "Book economy class on flights under 6 hours."
    proposal = improvement_proposals_repo().get(proposal_id, reader=MemoryReader.organisation())
    assert proposal["status"] == "applied" and proposal["decided_by"] == "owner1"
    item = memory_items_repo().get(item_id, reader=MemoryReader.organisation())
    assert item["statement"] == "Book economy class on flights under 6 hours."
    received = client.get("/api/memory/received", headers=_h(tokens["reader"])).json()["items"]
    assert [i["disputed"] for i in received] == [False]


def test_an_owner_of_only_one_of_the_items_domains_waits_for_the_admins(env, monkeypatch):
    from src.company_decisions.memory_conflicts import file_for_proposal
    from src.corporate_memory.review import auto_apply_if_allowed
    from src.repositories import memory_domains_repo

    client, tokens, finance = env
    legal = memory_domains_repo().create(
        name="Legal", slug="legal", description=None, icon=None, color=None, created_by="admin1"
    )
    _item_id, proposal_id = _contradiction(monkeypatch, "owner1", finance, legal)

    assert auto_apply_if_allowed(proposal_id) is None
    request = file_for_proposal(proposal_id)
    assert request["domain_id"] is None
    shown = client.get(f"{BASE}/{request['id']}", headers=_h(tokens["admin"])).json()
    assert shown["unowned"] is True

    moved = client.patch(f"{BASE}/{request['id']}", json={"domain_id": finance}, headers=_h(tokens["admin"]))
    assert (moved.status_code, moved.json()["detail"]["code"]) == (409, "memory_conflict_not_movable")
