from __future__ import annotations

import pytest

from tests.db_pg.test_company_decisions_api import decision_world

pytestmark = pytest.mark.pg_only


@pytest.fixture
def env(monkeypatch, seeded_app_both):
    monkeypatch.setattr("app.api.company_decisions.get_knowledge_enabled", lambda: True)
    return decision_world(monkeypatch, seeded_app_both)


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _record(client, token, domain, **extra):
    body = {"title": "Travel policy", "statement": "Economy class for flights under 6 hours.", "domain_id": domain}
    body.update(extra)
    return client.post("/api/decisions", json=body, headers=_h(token))


def test_decisions_and_requests_carry_their_area_name(env):
    client, tokens, finance = env
    decision = _record(client, tokens["owner"], finance).json()
    assert decision["domain_name"] == "Finance"
    assert client.get("/api/decisions", headers=_h(tokens["owner"])).json()["items"][0]["domain_name"] == "Finance"
    organization_wide = _record(client, tokens["admin"], None, title="Org rule").json()
    assert organization_wide["domain_name"] is None
    request = client.post(
        "/api/decision-requests",
        json={"question": "Do we hedge currency?", "domain_id": finance},
        headers=_h(tokens["reader"]),
    ).json()["request"]
    assert request["domain_name"] == "Finance"
    listed = client.get("/api/decision-requests?scope=mine&status=all", headers=_h(tokens["reader"])).json()["items"]
    assert [row["domain_name"] for row in listed] == ["Finance"]


def test_a_request_names_who_asked(env):
    client, tokens, finance = env
    request = client.post(
        "/api/decision-requests", json={"question": "Do we hedge?", "domain_id": finance}, headers=_h(tokens["reader"])
    ).json()["request"]
    assert request["requested_by_name"] == "Reader"
    seen = client.get(f"/api/decision-requests/{request['id']}", headers=_h(tokens["owner"])).json()
    assert seen["requested_by_name"] == "Reader"


def _auto_review(monkeypatch) -> None:
    from src.corporate_memory import delivery, review

    config = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 1}
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr(delivery, "get_memory_config", lambda: config)


def _retire_proposal(item_id: str) -> str:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    found = improvement_proposals_repo().list(action="retire", reader=MemoryReader.organisation())
    return next(p["id"] for p in found if p["target_id"] == item_id)


def _memory_item(finance: str) -> str:
    from src.corporate_memory import review
    from src.repositories import improvement_proposals_repo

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
    return review.decide(note["id"], decision="approve", actor_id="admin1")["item"]["id"]


def test_a_decision_lists_the_memory_items_it_settles(env, monkeypatch):
    from src.corporate_memory import delivery, review

    config = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 1}
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr(delivery, "get_memory_config", lambda: config)
    client, tokens, finance = env
    item_id = _memory_item(finance)
    plain = _record(client, tokens["owner"], finance, title="Plain").json()
    assert plain["settles"] == []
    settling = _record(client, tokens["owner"], finance, title="Travel class", contradicted_item_ids=[item_id]).json()
    assert settling["settles"] == [{"id": item_id, "title": "Flights"}]
    fetched = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["reader"])).json()
    assert fetched["settles"] == [{"id": item_id, "title": "Flights"}]
    listed = client.get("/api/decisions?status=all", headers=_h(tokens["owner"])).json()["items"]
    assert {row["title"]: len(row["settles"]) for row in listed} == {"Plain": 0, "Travel class": 1}


def test_settled_titles_stay_hidden_from_people_who_cannot_reach_the_item(env, monkeypatch):
    from src.corporate_memory import delivery, review

    config = {"enabled": True, "approval_policy": "auto", "min_distinct_users": 1}
    monkeypatch.setattr(review, "get_memory_config", lambda: config)
    monkeypatch.setattr(delivery, "get_memory_config", lambda: config)
    client, tokens, finance = env
    item_id = _memory_item(finance)
    settling = _record(client, tokens["admin"], None, title="Org rule", contradicted_item_ids=[item_id]).json()
    assert settling["settles"] == [{"id": item_id, "title": "Flights"}]
    outsider = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["outsider"]))
    assert outsider.status_code == 200
    assert outsider.json()["settles"] == []
    reader = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["reader"]))
    assert reader.json()["settles"] == [{"id": item_id, "title": "Flights"}]


def test_people_search_is_for_people_who_decide(env):
    client, tokens, finance = env
    found = client.get("/api/decisions/people?q=Head", headers=_h(tokens["owner"]))
    assert found.status_code == 200
    assert found.json() == {"people": [{"id": "head1", "name": "Head of Finance", "email": "head@example.com"}]}
    assert client.get("/api/decisions/people?q=Head", headers=_h(tokens["admin"])).status_code == 200
    assert client.get("/api/decisions/people?q=Head", headers=_h(tokens["reader"])).status_code == 403
    assert client.get("/api/decisions/people?q=Head", headers=_h(tokens["owner_agent"])).status_code == 403
    assert client.get("/api/decisions/people?q=H", headers=_h(tokens["owner"])).status_code == 422
    assert client.get("/api/decisions/people?q=Head").status_code in (401, 403)


def test_people_search_can_find_the_caller_too(env):
    client, tokens, finance = env
    found = client.get("/api/decisions/people?q=owner@example", headers=_h(tokens["owner"])).json()["people"]
    assert [p["id"] for p in found] == ["owner1"]


def test_a_request_names_the_people_it_is_routed_to(env):
    client, tokens, finance = env
    request = client.post(
        "/api/decision-requests", json={"question": "Do we hedge?", "domain_id": finance}, headers=_h(tokens["reader"])
    ).json()["request"]
    assert sorted(request["decider_names"]) == ["Head of Finance", "Owner"]
    assert sorted(request["decider_ids"]) == ["head1", "owner1"]
    assert request["unowned"] is False
    nobody = client.post(
        "/api/decision-requests", json={"question": "Who signs leases?"}, headers=_h(tokens["reader"])
    ).json()["request"]
    assert nobody["decider_names"] == []
    assert nobody["unowned"] is True
    decided = client.post(
        f"/api/decision-requests/{request['id']}/decision",
        json={"title": "Hedging", "statement": "We hedge."},
        headers=_h(tokens["owner"]),
    ).json()["request"]
    assert decided["decider_names"] == []


def test_an_approved_retirement_still_counts_and_a_rejected_one_does_not(env, monkeypatch):
    from src.corporate_memory import review

    _auto_review(monkeypatch)
    client, tokens, finance = env
    kept = _memory_item(finance)
    gone = _memory_item(finance)
    settling = _record(client, tokens["owner"], finance, contradicted_item_ids=[kept, gone]).json()
    assert settling["settles_count"] == 2
    review.decide(_retire_proposal(gone), decision="approve", actor_id="admin1")
    review.decide(_retire_proposal(kept), decision="reject", actor_id="admin1")
    after = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["reader"])).json()
    assert after["settles_count"] == 1
    assert [i["id"] for i in after["settles"]] == [gone]


def test_a_co_owner_who_cannot_reach_the_item_sees_nothing_of_it(env, monkeypatch):
    from src.repositories import memory_domains_repo

    _auto_review(monkeypatch)
    client, tokens, finance = env
    legal = memory_domains_repo().create(
        name="Legal", slug="legal", description=None, icon=None, color=None, created_by="admin1"
    )
    item_id = _memory_item(legal)
    settling = _record(client, tokens["admin"], finance, contradicted_item_ids=[item_id]).json()
    assert [i["id"] for i in settling["settles"]] == [item_id]
    owner = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["owner"])).json()
    assert owner["can_manage"] is True
    assert owner["settles_count"] == 0
    assert owner["settles"] == []
    reader = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["reader"])).json()
    assert reader["settles_count"] == 0
    assert reader["settles"] == []


def test_a_memory_failure_does_not_break_the_decision_list(env, monkeypatch):
    _auto_review(monkeypatch)
    client, tokens, finance = env
    item_id = _memory_item(finance)
    _record(client, tokens["owner"], finance, contradicted_item_ids=[item_id])

    from src.repositories import memory_items_repo

    real = memory_items_repo()

    class Broken:
        def __getattr__(self, name):
            return getattr(real, name)

        def current_many(self, *args, **kwargs):
            raise RuntimeError("memory is down")

    monkeypatch.setattr("src.repositories.memory_items_repo", lambda: Broken())
    listed = client.get("/api/decisions?status=all", headers=_h(tokens["owner"]))
    assert listed.status_code == 200
    assert listed.json()["items"][0]["settles"] == []
    assert listed.json()["items"][0]["settles_count"] == 0


def test_people_search_trims_its_query_before_checking_the_length(env):
    client, tokens, finance = env
    for q in ("%20%20%20", "%20a%20", "%20%20%20%20%20%20%20%20"):
        assert client.get(f"/api/decisions/people?q={q}", headers=_h(tokens["owner"])).status_code == 422
    padded = client.get("/api/decisions/people?q=%20%20Head%20%20", headers=_h(tokens["owner"]))
    assert padded.status_code == 200
    assert [p["id"] for p in padded.json()["people"]] == ["head1"]


def test_people_search_can_be_narrowed_to_people_who_decide_for_an_area(env):
    client, tokens, finance = env
    everyone = client.get("/api/decisions/people?q=example.com", headers=_h(tokens["owner"])).json()["people"]
    assert {"reader1", "curator1"} <= {p["id"] for p in everyone}
    deciders = client.get(
        f"/api/decisions/people?q=example.com&domain_id={finance}", headers=_h(tokens["owner"])
    ).json()["people"]
    assert sorted(p["id"] for p in deciders) == ["head1", "owner1"]
    admins = client.get(f"/api/decisions/people?q=admin&domain_id={finance}", headers=_h(tokens["owner"])).json()
    assert [p["id"] for p in admins["people"]] == ["admin1"]


def test_people_search_is_rate_limited(env, monkeypatch):
    monkeypatch.setattr("app.api._people_search.PEOPLE_SEARCH_PER_MINUTE", 2)

    class Counter:
        def __init__(self):
            self.used = {}

        def incr(self, key, ttl_s):
            self.used[key] = self.used.get(key, 0) + 1
            return self.used[key]

    counter = Counter()
    monkeypatch.setattr("app.coordination.factory.coordination", lambda: counter)
    client, tokens, finance = env
    codes = [client.get("/api/decisions/people?q=Head", headers=_h(tokens["head"])).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_settles_stay_empty_while_knowledge_is_off(env, monkeypatch):
    _auto_review(monkeypatch)
    client, tokens, finance = env
    item_id = _memory_item(finance)
    settling = _record(client, tokens["owner"], finance, contradicted_item_ids=[item_id]).json()
    monkeypatch.setattr("app.api.company_decisions.get_knowledge_enabled", lambda: False)
    off = client.get(f"/api/decisions/{settling['id']}", headers=_h(tokens["owner"])).json()
    assert off["settles_count"] == 0
    assert off["settles"] == []
