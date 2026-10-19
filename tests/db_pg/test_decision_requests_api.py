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
